// Project 5: AI evaluation and observability platform.
// One Log Analytics workspace and a workspace-based Application Insights for every AI
// workload, Foundry diagnostics, a dashboard (workbook), alerts with an action group,
// report storage, and a scheduled Container Apps job that runs the evaluation suites.
param location string = resourceGroup().location
param suffix string = uniqueString(resourceGroup().id)
param foundryName string
param foundryProject string
param acrName string
param image string
param environmentName string = 'cae-ch06'
param alertEmail string
param ragApiUrl string
param ragApiScope string
param foundryUserRoleId string
@description('Nightly at 02:30 UTC by default.')
param evalSchedule string = '30 2 * * *'
@description('Daily model spend (placeholder prices) that raises an alert.')
param dailyCostAlertUsd int = 50

var tags = { project: 'aibook', workload: 'project5-observability' }
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  metricsPublisher: '3913510d-42f4-4e42-8a64-420c390055eb'   // Monitoring Metrics Publisher
  blobContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
}

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = { name: foundryName }
resource project 'Microsoft.CognitiveServices/accounts/projects@2025-06-01' existing = {
  parent: foundry
  name: foundryProject
}
resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = { name: acrName }
resource env 'Microsoft.App/managedEnvironments@2025-01-01' existing = { name: environmentName }

// ------------------------------------------------------------------ telemetry store
resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-ai-${suffix}'
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 90
    workspaceCapping: { dailyQuotaGb: 20 }        // a runaway debug flag cannot burn the budget
  }
}

resource appi 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-ai-${suffix}'
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: law.id
    DisableLocalAuth: true                        // ingestion requires Entra (Monitoring Metrics Publisher)
    IngestionMode: 'LogAnalytics'
  }
}

// Foundry resource logs (requests, audit) and metrics (tokens, latency, throttling) to the same workspace.
resource foundryDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-ai'
  scope: foundry
  properties: {
    workspaceId: law.id
    logs: [ { categoryGroup: 'allLogs', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

// Connect the Foundry project to Application Insights (portal: Observability > Tracing),
// so agent traces and continuous evaluation results land in this resource.
resource appiConnection 'Microsoft.CognitiveServices/accounts/projects/connections@2025-06-01' = {
  parent: project
  name: 'appinsights'
  properties: {
    category: 'AppInsights'
    target: appi.id
    authType: 'ApiKey'
    credentials: { key: appi.properties.ConnectionString }
    metadata: { ResourceId: appi.id }
  }
}

// ------------------------------------------------------------------ reports
resource st 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'stevals${take(suffix, 12)}'
  location: location
  tags: tags
  sku: { name: 'Standard_ZRS' }
  kind: 'StorageV2'
  properties: {
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
  }
}
resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: st
  name: 'default'
  properties: { isVersioningEnabled: true }       // baselines keep their history
}
resource evals 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobs
  name: 'evaluations'
}

// ------------------------------------------------------------------ evaluation job
resource jobId 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-eval-job'
  location: location
  tags: tags
}

resource jobPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, jobId.id, roles.acrPull)
  scope: acr
  properties: {
    principalId: jobId.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
  }
}
resource jobJudge 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, jobId.id, roles.openAiUser)
  scope: foundry
  properties: {
    principalId: jobId.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser)
  }
}
resource jobAgents 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(project.id, jobId.id, foundryUserRoleId)
  scope: project
  properties: {
    principalId: jobId.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUserRoleId)
  }
}
resource jobTelemetry 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(appi.id, jobId.id, roles.metricsPublisher)
  scope: appi
  properties: {
    principalId: jobId.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.metricsPublisher)
  }
}
resource jobBlobs 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(evals.id, jobId.id, roles.blobContributor)
  scope: evals
  properties: {
    principalId: jobId.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobContributor)
  }
}

resource evalJob 'Microsoft.App/jobs@2025-01-01' = {
  name: 'job-eval-nightly'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${jobId.id}': {} } }
  dependsOn: [ jobPull ]
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Schedule'
      replicaTimeout: 3600
      replicaRetryLimit: 0                         // a failed gate is a result, not something to retry
      registries: [ { server: acr.properties.loginServer, identity: jobId.id } ]
      scheduleTriggerConfig: { cronExpression: evalSchedule, parallelism: 1, replicaCompletionCount: 1 }
    }
    template: {
      containers: [ {
        name: 'eval'
        image: image
        command: [
          'python', '-m', 'ch12_observability.platform.job'
          'ch12_observability/platform/suites/support-rag.yml'
          'ch12_observability/platform/suites/ops-agent.yml'
        ]
        env: [
          { name: 'AZURE_CLIENT_ID', value: jobId.properties.clientId }
          { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appi.properties.ConnectionString }
          { name: 'EVAL_STORAGE_URL', value: st.properties.primaryEndpoints.blob }
          { name: 'AZURE_OPENAI_ENDPOINT', value: 'https://${foundryName}.openai.azure.com/' }
          { name: 'PROJECT_ENDPOINT', value: 'https://${foundryName}.services.ai.azure.com/api/projects/${foundryProject}' }
          { name: 'JUDGE_DEPLOYMENT', value: 'gpt-5' }
          { name: 'CHAT_DEPLOYMENT', value: 'gpt-5-mini' }
          { name: 'RAG_API_URL', value: ragApiUrl }
          { name: 'RAG_API_SCOPE', value: ragApiScope }
        ]
        resources: { cpu: json('1.0'), memory: '2Gi' }
      } ]
    }
  }
}

// ------------------------------------------------------------------ dashboard
resource workbook 'Microsoft.Insights/workbooks@2023-06-01' = {
  name: guid(resourceGroup().id, 'ai-platform-workbook')
  location: location
  tags: tags
  kind: 'shared'
  properties: {
    displayName: 'AI platform health'
    category: 'workbook'
    sourceId: law.id
    serializedData: loadTextContent('workbook.json')
  }
}

// ------------------------------------------------------------------ alerts
resource ag 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: 'ag-ai-oncall'
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'aioncall'
    enabled: true
    emailReceivers: [ { name: 'oncall', emailAddress: alertEmail, useCommonAlertSchema: true } ]
  }
}

var alertDefs = [
  {
    name: 'tool-failure-rate'
    severity: 2
    description: 'More than 5 percent of tool calls failed in 15 minutes (refusals excluded).'
    frequency: 'PT5M'
    window: 'PT15M'
    query: '''
AppDependencies
| where Name startswith "execute_tool"
| extend outcome = coalesce(tostring(Properties["tool.outcome"]), iff(Success, "ok", "error"))
| where outcome != "refused"
| summarize calls = count(), failed = countif(outcome == "error")
| where calls >= 20
| extend rate = todouble(failed) / calls
| project rate
'''
    column: 'rate'
    operator: 'GreaterThan'
    threshold: json('0.05')
  }
  {
    name: 'model-throttling'
    severity: 2
    description: 'More than 2 percent of model calls returned 429 in 15 minutes.'
    frequency: 'PT5M'
    window: 'PT15M'
    query: '''
AppDependencies
| where tostring(Properties["gen_ai.operation.name"]) == "chat"
| summarize calls = count(), throttled = countif(ResultCode == "429")
| where calls >= 50
| extend rate = todouble(throttled) / calls
| project rate
'''
    column: 'rate'
    operator: 'GreaterThan'
    threshold: json('0.02')
  }
  {
    name: 'daily-model-cost'
    severity: 3
    description: 'Model spend over the last 24 hours is above the daily limit.'
    frequency: 'PT1H'
    window: 'P1D'
    query: '''
AppMetrics
| where Name == "app.llm.cost"
| summarize usd = sum(Sum)
'''
    column: 'usd'
    operator: 'GreaterThan'
    threshold: dailyCostAlertUsd
  }
  {
    name: 'evaluation-failed'
    severity: 2
    description: 'A scheduled evaluation suite failed a threshold or regressed against its baseline.'
    frequency: 'PT1H'
    window: 'PT6H'
    query: '''
AppMetrics
| where Name == "app.eval.score"
| where tostring(Properties["eval.passed"]) in ("False", "false")
| summarize failed_suites = dcount(tostring(Properties["eval.suite"]))
'''
    column: 'failed_suites'
    operator: 'GreaterThan'
    threshold: 0
  }
  {
    name: 'agent-latency-p95'
    severity: 3
    description: 'p95 agent run time above 30 seconds for 30 minutes.'
    frequency: 'PT15M'
    window: 'PT30M'
    query: '''
AppDependencies
| where tostring(Properties["gen_ai.operation.name"]) == "invoke_agent"
| summarize p95 = percentile(DurationMs, 95), runs = count()
| where runs >= 10
| project p95
'''
    column: 'p95'
    operator: 'GreaterThan'
    threshold: 30000
  }
]

resource alerts 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = [for a in alertDefs: {
  name: 'alert-${a.name}'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: a.name
    description: a.description
    severity: a.severity
    enabled: true
    scopes: [ law.id ]                            // workspace tables (AppDependencies, AppMetrics)
    evaluationFrequency: a.frequency
    windowSize: a.window
    autoMitigate: true
    criteria: {
      allOf: [ {
        query: a.query
        timeAggregation: 'Maximum'
        metricMeasureColumn: a.column
        operator: a.operator
        threshold: a.threshold
        failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
      } ]
    }
    actions: { actionGroups: [ ag.id ] }
  }
}]

output appInsightsConnectionString string = appi.properties.ConnectionString
output appInsightsId string = appi.id
output workspaceId string = law.id
output evalStorageUrl string = st.properties.primaryEndpoints.blob
output evalJobIdentityClientId string = jobId.properties.clientId
