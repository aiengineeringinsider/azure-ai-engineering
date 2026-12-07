// Project 2: multi-agent research. An API that accepts questions, a Service Bus queue,
// an event-driven Container Apps job that runs the agents, and Cosmos DB for run state
// and step checkpoints. Reuses the Chapter 6 environment and registry, the Chapter 7
// Foundry resource, and the Project 1 search index.
param location string = resourceGroup().location
param suffix string = uniqueString(resourceGroup().id)
param foundryName string
param foundryProject string
param searchName string
param acrName string
param image string
param environmentName string = 'cae-ch06'
param apiClientId string
param foundryUserRoleId string

var tags = { project: 'aibook', workload: 'project2-research' }
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  searchIndexDataReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
  sbReceiver: '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0'
  sbSender: '69a216fc-b8fb-44d8-bc22-1f3c2cd27a39'
}

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = { name: foundryName }
resource search 'Microsoft.Search/searchServices@2025-05-01' existing = { name: searchName }
resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = { name: acrName }
resource env 'Microsoft.App/managedEnvironments@2025-01-01' existing = { name: environmentName }

// ------------------------------------------------------------------ queue
resource sb 'Microsoft.ServiceBus/namespaces@2024-01-01' = {
  name: 'sb-research-${suffix}'
  location: location
  tags: tags
  sku: { name: 'Standard', tier: 'Standard' }
  properties: { disableLocalAuth: true, minimumTlsVersion: '1.2' }
}
resource requests 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' = {
  parent: sb
  name: 'research-requests'
  properties: {
    lockDuration: 'PT5M'                       // the worker renews it for long runs
    maxDeliveryCount: 3                        // checkpoints make retries cheap; then dead-letter
    deadLetteringOnMessageExpiration: true
    defaultMessageTimeToLive: 'P1D'
    requiresDuplicateDetection: true           // message_id = run_id
    duplicateDetectionHistoryTimeWindow: 'PT1H'
  }
}

// ------------------------------------------------------------------ state
resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' = {
  name: 'cosmos-research-${suffix}'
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
  name: 'research'
  properties: { resource: { id: 'research' } }
}
resource runs 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-11-15' = {
  parent: db
  name: 'runs'
  properties: { resource: {
    id: 'runs'
    partitionKey: { paths: [ '/run_id' ], kind: 'Hash' }   // a run and its checkpoints share a partition
    defaultTtl: 7776000
  } }
}

// ------------------------------------------------------------------ identities
resource apiId 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-research-api'
  location: location
  tags: tags
}
resource workerId 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-research-worker'
  location: location
  tags: tags
}

// API: send messages, read and write runs. Nothing else.
resource apiPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, apiId.id, roles.acrPull)
  scope: acr
  properties: { principalId: apiId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull) }
}
resource apiSend 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(requests.id, apiId.id, roles.sbSender)
  scope: requests
  properties: { principalId: apiId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.sbSender) }
}
resource apiCosmos 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-11-15' = {
  parent: cosmos
  name: guid(db.id, apiId.id, 'data-contributor')
  properties: { principalId: apiId.properties.principalId, scope: '${cosmos.id}/dbs/research'
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002' }
}

// Worker: receive messages, models, search (read only), run state.
resource workerPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, workerId.id, roles.acrPull)
  scope: acr
  properties: { principalId: workerId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull) }
}
resource workerRecv 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(requests.id, workerId.id, roles.sbReceiver)
  scope: requests
  properties: { principalId: workerId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.sbReceiver) }
}
resource workerFoundry 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, workerId.id, foundryUserRoleId)
  scope: foundry
  properties: { principalId: workerId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUserRoleId) }
}
resource workerSearch 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(search.id, workerId.id, roles.searchIndexDataReader)
  scope: search
  properties: { principalId: workerId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.searchIndexDataReader) }
}
resource workerCosmos 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-11-15' = {
  parent: cosmos
  name: guid(db.id, workerId.id, 'data-contributor')
  properties: { principalId: workerId.properties.principalId, scope: '${cosmos.id}/dbs/research'
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002' }
}

var common = [
  { name: 'FOUNDRY_RESOURCE', value: foundryName }
  { name: 'FOUNDRY_PROJECT', value: foundryProject }
  { name: 'CHAT_DEPLOYMENT', value: 'chat' }
  { name: 'SMALL_DEPLOYMENT', value: 'chat' }         // point at a smaller deployment to cut cost
  { name: 'COSMOS_ENDPOINT', value: cosmos.properties.documentEndpoint }
  { name: 'SERVICEBUS_FQDN', value: '${sb.name}.servicebus.windows.net' }
  { name: 'SEARCH_ENDPOINT', value: 'https://${searchName}.search.windows.net' }
  { name: 'SEARCH_INDEX', value: 'docs-v1' }
]

// ------------------------------------------------------------------ worker job
resource worker 'Microsoft.App/jobs@2025-01-01' = {
  name: 'job-research-worker'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${workerId.id}': {} } }
  dependsOn: [ workerPull, workerRecv ]
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Event'
      replicaTimeout: 3600                     // the run's own deadline is shorter (Budget)
      replicaRetryLimit: 0                     // Service Bus redelivery is the retry mechanism
      registries: [ { server: acr.properties.loginServer, identity: workerId.id } ]
      eventTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
        scale: {
          minExecutions: 0
          maxExecutions: 10                    // caps concurrent runs, and model spend with it
          pollingInterval: 15
          rules: [ {
            name: 'research-queue'
            type: 'azure-servicebus'
            metadata: { namespace: sb.name, queueName: requests.name, messageCount: '1' }
            identity: workerId.id
          } ]
        }
      }
    }
    template: {
      containers: [ {
        name: 'worker'
        image: image
        command: [ 'python', '-m', 'ch11_multiagent.research.worker' ]
        env: concat(common, [ { name: 'AZURE_CLIENT_ID', value: workerId.properties.clientId } ])
        resources: { cpu: json('1.0'), memory: '2Gi' }
      } ]
    }
  }
}

// ------------------------------------------------------------------ API
resource api 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-research-api'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${apiId.id}': {} } }
  dependsOn: [ apiPull ]
  properties: {
    environmentId: env.id
    configuration: {
      ingress: { external: true, targetPort: 8000, transport: 'auto' }
      registries: [ { server: acr.properties.loginServer, identity: apiId.id } ]
    }
    template: {
      containers: [ {
        name: 'api'
        image: image
        command: [ 'uvicorn', 'ch11_multiagent.research.api:app', '--host', '0.0.0.0', '--port', '8000' ]
        env: concat(common, [ { name: 'AZURE_CLIENT_ID', value: apiId.properties.clientId } ])
        resources: { cpu: json('0.5'), memory: '1Gi' }
      } ]
      scale: { minReplicas: 1, maxReplicas: 3 }
    }
  }
}
resource apiAuth 'Microsoft.App/containerApps/authConfigs@2025-01-01' = {
  parent: api
  name: 'current'
  properties: {
    platform: { enabled: true }
    globalValidation: { unauthenticatedClientAction: 'Return401' }
    identityProviders: { azureActiveDirectory: {
      enabled: true
      registration: { clientId: apiClientId, openIdIssuer: '${environment().authentication.loginEndpoint}${tenant().tenantId}/v2.0' }
      validation: { allowedAudiences: [ 'api://${apiClientId}' ] }
    } }
  }
}

output apiUrl string = 'https://${api.properties.configuration.ingress.fqdn}'
output serviceBus string = '${sb.name}.servicebus.windows.net'
