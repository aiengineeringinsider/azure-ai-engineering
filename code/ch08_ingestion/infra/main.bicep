// Lab 8: event-driven ingestion. Blob upload -> Event Grid (system topic, managed identity)
// -> Service Bus queue (buffer, retries, dead-letter) -> Function on Flex Consumption
// -> Document Intelligence + Azure OpenAI embeddings -> AI Search. No keys anywhere.
param location string = resourceGroup().location
param suffix string = uniqueString(resourceGroup().id)
param docsStorageName string                     // Chapter 4 storage account holding the `docs` container
param foundryName string
param searchName string
param searchIndex string = 'docs-v1'
param embedDeployment string = 'embed'

var tags = { project: 'aibook', chapter: 'ch08', env: 'lab' }
var roles = {
  blobOwner: 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
  blobReader: '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'
  blobContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  sbReceiver: '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0'
  sbSender: '69a216fc-b8fb-44d8-bc22-1f3c2cd27a39'
  searchIndexContributor: '8ebe5a00-799e-43f5-93ac-243d3dce84a7'
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  cogServicesUser: 'a97b65f3-24c7-4388-baec-2e87135dc908'
}

resource docs 'Microsoft.Storage/storageAccounts@2023-05-01' existing = { name: docsStorageName }
resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = { name: foundryName }
resource search 'Microsoft.Search/searchServices@2025-05-01' existing = { name: searchName }

// ------------------------------------------------------------------ identity
resource fnId 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-ingest-fn'
  location: location
  tags: tags
}

// ------------------------------------------------------------------ messaging
resource sb 'Microsoft.ServiceBus/namespaces@2024-01-01' = {
  name: 'sb-ingest-${suffix}'
  location: location
  tags: tags
  sku: { name: 'Standard', tier: 'Standard' }
  properties: { disableLocalAuth: true, minimumTlsVersion: '1.2' }
}

resource queue 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' = {
  parent: sb
  name: 'ingest'
  properties: {
    lockDuration: 'PT5M'                         // long enough for one large PDF; the host renews it
    maxDeliveryCount: 5                          // then dead-letter
    deadLetteringOnMessageExpiration: true
    defaultMessageTimeToLive: 'P7D'
    requiresDuplicateDetection: true             // Event Grid retries can duplicate deliveries
    duplicateDetectionHistoryTimeWindow: 'PT10M'
  }
}

// ------------------------------------------------------------------ Event Grid
resource egDeadLetter 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  name: '${docs.name}/default/eg-deadletter'
}

resource topic 'Microsoft.EventGrid/systemTopics@2025-02-15' = {
  name: 'egst-${docsStorageName}'
  location: location
  tags: tags
  identity: { type: 'SystemAssigned' }
  properties: { source: docs.id, topicType: 'Microsoft.Storage.StorageAccounts' }
}

resource topicSends 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(queue.id, topic.id, roles.sbSender)
  scope: queue
  properties: { principalId: topic.identity.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.sbSender) }
}
resource topicDeadLetters 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(docs.id, topic.id, roles.blobContributor)
  scope: docs
  properties: { principalId: topic.identity.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobContributor) }
}

resource sub 'Microsoft.EventGrid/systemTopics/eventSubscriptions@2025-02-15' = {
  parent: topic
  name: 'docs-to-ingest-queue'
  dependsOn: [ topicSends, topicDeadLetters ]
  properties: {
    eventDeliverySchema: 'EventGridSchema'
    filter: {
      includedEventTypes: [ 'Microsoft.Storage.BlobCreated', 'Microsoft.Storage.BlobDeleted' ]
      subjectBeginsWith: '/blobServices/default/containers/docs/'
      // BlobCreated fires once per committed blob; ignore zero-byte placeholders
      advancedFilters: [ { operatorType: 'NumberGreaterThan', key: 'data.contentLength', value: 0 } ]
    }
    deliveryWithResourceIdentity: {
      identity: { type: 'SystemAssigned' }
      destination: { endpointType: 'ServiceBusQueue', properties: { resourceId: queue.id } }
    }
    retryPolicy: { maxDeliveryAttempts: 30, eventTimeToLiveInMinutes: 1440 }
    deadLetterWithResourceIdentity: {
      identity: { type: 'SystemAssigned' }
      deadLetterDestination: {
        endpointType: 'StorageBlob'
        properties: { resourceId: docs.id, blobContainerName: 'eg-deadletter' }
      }
    }
  }
}

// ------------------------------------------------------------------ Function App (Flex Consumption)
resource fnStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'stfn${suffix}'
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: { allowSharedKeyAccess: false, minimumTlsVersion: 'TLS1_2', allowBlobPublicAccess: false }
}
resource deployContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  name: '${fnStorage.name}/default/app-package'
}

resource appi 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-ingest-${suffix}'
  location: location
  kind: 'web'
  tags: tags
  properties: { Application_Type: 'web', DisableLocalAuth: false }
}

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: 'plan-ingest-${suffix}'
  location: location
  tags: tags
  kind: 'functionapp'
  sku: { name: 'FC1', tier: 'FlexConsumption' }
  properties: { reserved: true }
}

resource fn 'Microsoft.Web/sites@2024-04-01' = {
  name: 'func-ingest-${suffix}'
  location: location
  tags: tags
  kind: 'functionapp,linux'
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${fnId.id}': {} } }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${fnStorage.properties.primaryEndpoints.blob}app-package'
          authentication: { type: 'UserAssignedIdentity', userAssignedIdentityResourceId: fnId.id }
        }
      }
      runtime: { name: 'python', version: '3.12' }
      scaleAndConcurrency: { maximumInstanceCount: 20, instanceMemoryMB: 2048 }
    }
    siteConfig: {
      appSettings: [
        { name: 'AzureWebJobsStorage__accountName', value: fnStorage.name }
        { name: 'AzureWebJobsStorage__credential', value: 'managedidentity' }
        { name: 'AzureWebJobsStorage__clientId', value: fnId.properties.clientId }
        { name: 'ServiceBusConnection__fullyQualifiedNamespace', value: '${sb.name}.servicebus.windows.net' }
        { name: 'ServiceBusConnection__credential', value: 'managedidentity' }
        { name: 'ServiceBusConnection__clientId', value: fnId.properties.clientId }
        { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appi.properties.ConnectionString }
        { name: 'AZURE_CLIENT_ID', value: fnId.properties.clientId }
        { name: 'FOUNDRY_RESOURCE', value: foundryName }
        { name: 'EMBED_DEPLOYMENT', value: embedDeployment }
        { name: 'SEARCH_ENDPOINT', value: 'https://${searchName}.search.windows.net' }
        { name: 'SEARCH_INDEX', value: searchIndex }
      ]
    }
  }
}

// ------------------------------------------------------------------ data-plane roles for the function
// Each grant is scoped to one resource (a loop without `scope` would grant at resource-group level).
resource fnHostBlob 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(fnStorage.id, fnId.id, roles.blobOwner)
  scope: fnStorage
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobOwner) }
}
resource fnDocsRead 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(docs.id, fnId.id, roles.blobReader)
  scope: docs
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobReader) }
}
resource fnSbRecv 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(sb.id, fnId.id, roles.sbReceiver)
  scope: sb
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.sbReceiver) }
}
resource fnSearch 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(search.id, fnId.id, roles.searchIndexContributor)
  scope: search
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.searchIndexContributor) }
}
resource fnOpenAi 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, fnId.id, roles.openAiUser)
  scope: foundry
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser) }
}
resource fnDocIntel 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, fnId.id, roles.cogServicesUser)
  scope: foundry
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.cogServicesUser) }
}

output functionApp string = fn.name
output serviceBus string = sb.name
