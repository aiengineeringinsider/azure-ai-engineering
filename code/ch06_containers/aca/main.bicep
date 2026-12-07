// Chapter 6 lab: the containerized RAG API on Azure Container Apps.
// Creates: Log Analytics, a workload-profile environment, a user-assigned identity with
// AcrPull + data-plane roles, the API app (multiple-revision mode, probes, HTTP scaling),
// and an event-driven re-indexing job scaled by Service Bus through the same identity.
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param acrName string
param image string                               // e.g. acraibook.azurecr.io/rag-api:1.0.0
param appVersion string
param foundryName string
param searchName string
param serviceBusNamespace string
param indexQueue string = 'reindex'
@description('Enable the Dapr sidecar for the API (service invocation and pub/sub).')
param enableDapr bool = false
param minReplicas int = 1                        // 1 avoids cold start on an interactive API
param maxReplicas int = 10

var tags = { project: 'aibook', chapter: 'ch06', env: 'lab' }

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = { name: acrName }
resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = { name: foundryName }
resource search 'Microsoft.Search/searchServices@2025-05-01' existing = { name: searchName }
resource sb 'Microsoft.ServiceBus/namespaces@2024-01-01' existing = { name: serviceBusNamespace }

resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'law-ch06'
  location: location
  tags: tags
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 30 }
}

resource env 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: 'cae-ch06'
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: law.properties.customerId
        sharedKey: law.listKeys().primarySharedKey
      }
    }
    workloadProfiles: [ { name: 'Consumption', workloadProfileType: 'Consumption' } ]
  }
}

resource id 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-rag-api'
  location: location
  tags: tags
}

// The job gets its own identity: it needs write-side rights the API must never have.
resource jobId 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-reindex-job'
  location: location
  tags: tags
}

// Built-in role definition IDs (stable across tenants)
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  searchIndexDataReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
  serviceBusDataReceiver: '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0'
  searchServiceContributor: '7ca78c08-252a-4471-8644-bb5ff32d4ba0'
}

resource pull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, id.id, roles.acrPull)
  scope: acr
  properties: { principalId: id.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull) }
}
resource oai 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, id.id, roles.openAiUser)
  scope: foundry
  properties: { principalId: id.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser) }
}
resource srch 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(search.id, id.id, roles.searchIndexDataReader)
  scope: search
  properties: { principalId: id.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.searchIndexDataReader) }
}
resource jobPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, jobId.id, roles.acrPull)
  scope: acr
  properties: { principalId: jobId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull) }
}
resource sbRecv 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(sb.id, jobId.id, roles.serviceBusDataReceiver)
  scope: sb
  properties: { principalId: jobId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.serviceBusDataReceiver) }
}
resource jobSearch 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(search.id, jobId.id, roles.searchServiceContributor)
  scope: search
  properties: { principalId: jobId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.searchServiceContributor) }
}

var appEnv = [
  { name: 'AZURE_CLIENT_ID', value: id.properties.clientId }
  { name: 'FOUNDRY_RESOURCE', value: foundryName }
  { name: 'SEARCH_ENDPOINT', value: 'https://${searchName}.search.windows.net' }
  { name: 'APP_VERSION', value: appVersion }
]

resource api 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-rag-api'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${id.id}': {} } }
  dependsOn: [ pull ]                            // the first revision must be able to pull
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Multiple'            // enables traffic splitting between revisions
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
        traffic: [ { latestRevision: true, weight: 100 } ]
      }
      registries: [ { server: acr.properties.loginServer, identity: id.id } ]
      dapr: enableDapr ? { enabled: true, appId: 'rag-api', appPort: 8000, appProtocol: 'http' } : null
    }
    template: {
      revisionSuffix: replace(appVersion, '.', '-')
      containers: [
        {
          name: 'api'
          image: image
          env: appEnv
          resources: { cpu: json('1.0'), memory: '2Gi' }
          probes: [
            { type: 'Startup', httpGet: { path: '/readyz', port: 8000 }, periodSeconds: 3, failureThreshold: 20 }
            { type: 'Readiness', httpGet: { path: '/readyz', port: 8000 }, periodSeconds: 10, failureThreshold: 3 }
            { type: 'Liveness', httpGet: { path: '/healthz', port: 8000 }, periodSeconds: 15, failureThreshold: 3 }
          ]
        }
      ]
      scale: {
        minReplicas: minReplicas
        maxReplicas: maxReplicas
        rules: [
          // LLM calls are slow: a replica holding 20 open requests is busy even at low CPU
          { name: 'http-concurrency', http: { metadata: { concurrentRequests: '20' } } }
        ]
      }
    }
  }
}

// Event-driven job: one execution per batch of messages on the re-index queue.
resource reindex 'Microsoft.App/jobs@2025-01-01' = {
  name: 'job-reindex'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${jobId.id}': {} } }
  dependsOn: [ jobPull, sbRecv, jobSearch ]
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Event'
      replicaTimeout: 1800
      replicaRetryLimit: 2
      registries: [ { server: acr.properties.loginServer, identity: jobId.id } ]
      eventTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
        scale: {
          minExecutions: 0
          maxExecutions: 5
          pollingInterval: 30
          rules: [
            {
              name: 'reindex-queue'
              type: 'azure-servicebus'
              metadata: {
                namespace: serviceBusNamespace
                queueName: indexQueue
                messageCount: '1'
              }
              identity: jobId.id                 // KEDA authenticates with the managed identity
            }
          ]
        }
      }
    }
    template: {
      containers: [
        {
          name: 'reindex'
          image: image
          command: [ 'python', '-m', 'ch06_containers.reindex_job' ]
          env: [
            { name: 'AZURE_CLIENT_ID', value: jobId.properties.clientId }
            { name: 'SEARCH_ENDPOINT', value: 'https://${searchName}.search.windows.net' }
            { name: 'SERVICEBUS_NAMESPACE', value: '${serviceBusNamespace}.servicebus.windows.net' }
            { name: 'INDEX_QUEUE', value: indexQueue }
          ]
          resources: { cpu: json('1.0'), memory: '2Gi' }
        }
      ]
    }
  }
}

output fqdn string = api.properties.configuration.ingress.fqdn
output latestRevision string = api.properties.latestRevisionName
output identityClientId string = id.properties.clientId
