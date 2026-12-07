// Project 1 platform: AI Search (keyless, semantic ranker, 2 replicas), Cosmos DB for
// conversation history (keyless), the RAG API on Container Apps with built-in Entra ID
// authentication, Application Insights, and alerts. Reuses the Chapter 6 environment and ACR.
param location string = resourceGroup().location
param suffix string = uniqueString(resourceGroup().id)
param foundryName string
param acrName string
param image string
param environmentName string = 'cae-ch06'
@description('Client ID of the Entra app registration that represents the chatbot API')
param apiClientId string
param searchReplicas int = 2                     // 2 replicas: read SLA; 3: read-write SLA
param alertEmail string

var tags = { project: 'aibook', workload: 'project1-rag' }
var roles = {
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  searchIndexDataReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
}

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = { name: foundryName }
resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = { name: acrName }
resource env 'Microsoft.App/managedEnvironments@2025-01-01' existing = { name: environmentName }

// ------------------------------------------------------------------ AI Search
resource search 'Microsoft.Search/searchServices@2025-05-01' = {
  name: 'srch-rag-${suffix}'
  location: location
  tags: tags
  sku: { name: 'standard' }
  identity: { type: 'SystemAssigned' }           // used by the vectorizer to call Azure OpenAI
  properties: {
    replicaCount: searchReplicas
    partitionCount: 1
    semanticSearch: 'standard'
    disableLocalAuth: true                       // Entra ID only; no admin or query keys
    publicNetworkAccess: 'enabled'               // 'disabled' + private endpoint in production (Chapter 5)
  }
}

resource searchCallsOpenAI 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, search.id, roles.openAiUser)
  scope: foundry
  properties: { principalId: search.identity.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser) }
}

// ------------------------------------------------------------------ Cosmos DB (conversation history)
resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' = {
  name: 'cosmos-rag-${suffix}'
  location: location
  tags: tags
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    locations: [ { locationName: location, failoverPriority: 0 } ]
    capabilities: [ { name: 'EnableServerless' } ]
    disableLocalAuth: true
    minimalTlsVersion: 'Tls12'
  }
}
resource db 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-11-15' = {
  parent: cosmos
  name: 'rag'
  properties: { resource: { id: 'rag' } }
}
resource conversations 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-11-15' = {
  parent: db
  name: 'conversations'
  properties: {
    resource: {
      id: 'conversations'
      partitionKey: { paths: [ '/userId' ], kind: 'Hash' }
      defaultTtl: 2592000                        // 30 days: chats are not records
    }
  }
}

// ------------------------------------------------------------------ app identity and roles
resource appId 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-rag-chatbot'
  location: location
  tags: tags
}
resource appPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, appId.id, roles.acrPull)
  scope: acr
  properties: { principalId: appId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull) }
}
resource appOpenAI 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, appId.id, roles.openAiUser)
  scope: foundry
  properties: { principalId: appId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser) }
}
resource appSearch 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(search.id, appId.id, roles.searchIndexDataReader)
  scope: search
  properties: { principalId: appId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.searchIndexDataReader) }
}
// Cosmos DB data plane uses its own RBAC: Built-in Data Contributor, scoped to the database
resource appCosmos 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-11-15' = {
  parent: cosmos
  name: guid(db.id, appId.id, 'data-contributor')
  properties: {
    principalId: appId.properties.principalId
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002'
    scope: '${cosmos.id}/dbs/rag'
  }
}

// ------------------------------------------------------------------ monitoring
resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'law-rag-${suffix}'
  location: location
  tags: tags
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 30 }
}
resource appi 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-rag-${suffix}'
  location: location
  kind: 'web'
  tags: tags
  properties: { Application_Type: 'web', WorkspaceResourceId: law.id }
}

// ------------------------------------------------------------------ the API
resource api 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-rag-chatbot'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${appId.id}': {} } }
  dependsOn: [ appPull ]
  properties: {
    environmentId: env.id
    configuration: {
      activeRevisionsMode: 'Multiple'
      ingress: { external: true, targetPort: 8000, transport: 'auto' }
      registries: [ { server: acr.properties.loginServer, identity: appId.id } ]
    }
    template: {
      containers: [ {
        name: 'api'
        image: image
        command: [ 'uvicorn', 'ch09_rag.app.main:app', '--host', '0.0.0.0', '--port', '8000' ]
        env: [
          { name: 'AZURE_CLIENT_ID', value: appId.properties.clientId }
          { name: 'FOUNDRY_RESOURCE', value: foundryName }
          { name: 'CHAT_DEPLOYMENT', value: 'chat' }
          { name: 'EMBED_DEPLOYMENT', value: 'embed' }
          { name: 'SEARCH_ENDPOINT', value: 'https://${search.name}.search.windows.net' }
          { name: 'SEARCH_INDEX', value: 'docs-v1' }
          { name: 'COSMOS_ENDPOINT', value: cosmos.properties.documentEndpoint }
          { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appi.properties.ConnectionString }
        ]
        resources: { cpu: json('1.0'), memory: '2Gi' }
        probes: [
          { type: 'Liveness', httpGet: { path: '/healthz', port: 8000 } }
          { type: 'Readiness', httpGet: { path: '/healthz', port: 8000 } }
        ]
      } ]
      scale: {
        minReplicas: 1
        maxReplicas: 10
        rules: [ { name: 'http', http: { metadata: { concurrentRequests: '20' } } } ]
      }
    }
  }
}

// Built-in authentication: Container Apps validates the Entra ID token before the request
// reaches the code, and forwards the user's claims (including groups) in X-MS-CLIENT-PRINCIPAL.
resource auth 'Microsoft.App/containerApps/authConfigs@2025-01-01' = {
  parent: api
  name: 'current'
  properties: {
    platform: { enabled: true }
    globalValidation: { unauthenticatedClientAction: 'Return401', excludedPaths: [ '/healthz' ] }
    identityProviders: {
      azureActiveDirectory: {
        enabled: true
        registration: { clientId: apiClientId, openIdIssuer: '${environment().authentication.loginEndpoint}${tenant().tenantId}/v2.0' }
        validation: { allowedAudiences: [ 'api://${apiClientId}' ] }
      }
    }
  }
}

// ------------------------------------------------------------------ alerts
resource ag 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: 'ag-rag-oncall'
  location: 'global'
  properties: {
    groupShortName: 'ragoncall'
    enabled: true
    emailReceivers: [ { name: 'oncall', emailAddress: alertEmail, useCommonAlertSchema: true } ]
  }
}

resource latencyAlert 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = {
  name: 'rag-p95-latency'
  location: location
  properties: {
    displayName: 'RAG chat p95 latency above 8 s'
    severity: 2
    enabled: true
    scopes: [ appi.id ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    criteria: { allOf: [ {
      query: 'requests | where name has "/chat" | summarize p95 = percentile(duration, 95)'
      timeAggregation: 'Maximum'
      metricMeasureColumn: 'p95'
      operator: 'GreaterThan'
      threshold: 8000
      failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
    } ] }
    actions: { actionGroups: [ ag.id ] }
  }
}

resource groundedAlert 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = {
  name: 'rag-ungrounded-rate'
  location: location
  properties: {
    displayName: 'More than 25% of answers without citations'
    severity: 3
    enabled: true
    scopes: [ appi.id ]
    evaluationFrequency: 'PT15M'
    windowSize: 'PT1H'
    criteria: { allOf: [ {
      query: 'dependencies | where name == "rag.chat" | extend g = tostring(customDimensions["rag.grounded"]) | summarize rate = 100.0 * countif(g == "False") / count()'
      timeAggregation: 'Maximum'
      metricMeasureColumn: 'rate'
      operator: 'GreaterThan'
      threshold: 25
      failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
    } ] }
    actions: { actionGroups: [ ag.id ] }
  }
}

output apiUrl string = 'https://${api.properties.configuration.ingress.fqdn}'
output searchEndpoint string = 'https://${search.name}.search.windows.net'
