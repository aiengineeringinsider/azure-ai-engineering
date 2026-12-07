// Project 3: insurance claims automation. Blob upload -> Event Grid -> Service Bus stage
// queues -> Azure Functions (Flex Consumption) -> Document Intelligence and Foundry models,
// Azure ML risk endpoint, rules, human approval, payment. Cosmos DB holds claim state.
param location string = resourceGroup().location
param suffix string = uniqueString(resourceGroup().id)
param foundryName string
param riskScoringUri string                    // from `az ml online-endpoint show`
@description('Client ID of the app registration users sign in to for reviews')
param reviewApiClientId string

var tags = { project: 'aibook', workload: 'project3-claims', dataClass: 'confidential-pii' }
var roles = {
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  cognitiveServicesUser: 'a97b65f3-24c7-4388-baec-2e87135dc908'
  sbReceiver: '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0'
  sbSender: '69a216fc-b8fb-44d8-bc22-1f3c2cd27a39'
  blobOwner: 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
  blobReader: '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'
}
var stages = [ 'claims-extract', 'claims-score', 'claims-decide', 'claims-review', 'claims-pay' ]

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = { name: foundryName }

// ------------------------------------------------------------------ messaging
resource sb 'Microsoft.ServiceBus/namespaces@2024-01-01' = {
  name: 'sb-claims-${suffix}'
  location: location
  tags: tags
  sku: { name: 'Standard', tier: 'Standard' }
  properties: { disableLocalAuth: true, minimumTlsVersion: '1.2' }
}
resource queues 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' = [for q in stages: {
  parent: sb
  name: q
  properties: {
    lockDuration: 'PT5M'
    maxDeliveryCount: 5                        // matches MAX_DELIVERY in function_app.py
    deadLetteringOnMessageExpiration: true
    defaultMessageTimeToLive: 'P14D'
    requiresDuplicateDetection: true           // message_id = <claim>:<queue>
    duplicateDetectionHistoryTimeWindow: 'PT1H'
  }
}]

// ------------------------------------------------------------------ claim documents
resource docs 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'stclaims${suffix}'
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_ZRS' }
  properties: { allowSharedKeyAccess: false, minimumTlsVersion: 'TLS1_2', allowBlobPublicAccess: false
    supportsHttpsTrafficOnly: true }
}
resource docsBlob 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: docs
  name: 'default'
  properties: { deleteRetentionPolicy: { enabled: true, days: 30 }, isVersioningEnabled: true }
}
resource inbox 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: docsBlob
  name: 'fnol'
}

// ------------------------------------------------------------------ state
resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' = {
  name: 'cosmos-claims-${suffix}'
  location: location
  tags: tags
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    locations: [ { locationName: location, failoverPriority: 0, isZoneRedundant: true } ]
    disableLocalAuth: true
    minimalTlsVersion: 'Tls12'
    backupPolicy: { type: 'Continuous', continuousModeProperties: { tier: 'Continuous30Days' } }
  }
}
resource db 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-11-15' = {
  parent: cosmos
  name: 'claims'
  properties: { resource: { id: 'claims' }, options: { autoscaleSettings: { maxThroughput: 1000 } } }
}
resource claimsC 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-11-15' = {
  parent: db
  name: 'claims'
  properties: { resource: { id: 'claims', partitionKey: { paths: [ '/claim_id' ], kind: 'Hash' } } }
}
resource policiesC 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-11-15' = {
  parent: db
  name: 'policies'
  properties: { resource: { id: 'policies', partitionKey: { paths: [ '/number' ], kind: 'Hash' } } }
}

// ------------------------------------------------------------------ Function App
resource fnId 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-claims-func'
  location: location
  tags: tags
}
resource fnStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'stfnclaims${take(suffix, 10)}'
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: { allowSharedKeyAccess: false, minimumTlsVersion: 'TLS1_2', allowBlobPublicAccess: false }
}
resource pkg 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  name: '${fnStorage.name}/default/app-package'
}
resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'law-claims-${suffix}'
  location: location
  tags: tags
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 90 }
}
resource appi 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-claims-${suffix}'
  location: location
  kind: 'web'
  tags: tags
  properties: { Application_Type: 'web', WorkspaceResourceId: law.id }
}
resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: 'plan-claims-${suffix}'
  location: location
  tags: tags
  kind: 'functionapp'
  sku: { name: 'FC1', tier: 'FlexConsumption' }
  properties: { reserved: true }
}
resource fn 'Microsoft.Web/sites@2024-04-01' = {
  name: 'func-claims-${suffix}'
  location: location
  tags: tags
  kind: 'functionapp,linux'
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${fnId.id}': {} } }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    functionAppConfig: {
      deployment: { storage: {
        type: 'blobContainer'
        value: '${fnStorage.properties.primaryEndpoints.blob}app-package'
        authentication: { type: 'UserAssignedIdentity', userAssignedIdentityResourceId: fnId.id }
      } }
      runtime: { name: 'python', version: '3.12' }
      scaleAndConcurrency: { maximumInstanceCount: 40, instanceMemoryMB: 2048 }
    }
    siteConfig: { appSettings: [
      { name: 'AzureWebJobsStorage__accountName', value: fnStorage.name }
      { name: 'AzureWebJobsStorage__credential', value: 'managedidentity' }
      { name: 'AzureWebJobsStorage__clientId', value: fnId.properties.clientId }
      { name: 'ServiceBusConnection__fullyQualifiedNamespace', value: '${sb.name}.servicebus.windows.net' }
      { name: 'ServiceBusConnection__credential', value: 'managedidentity' }
      { name: 'ServiceBusConnection__clientId', value: fnId.properties.clientId }
      { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appi.properties.ConnectionString }
      { name: 'AZURE_CLIENT_ID', value: fnId.properties.clientId }
      { name: 'FOUNDRY_RESOURCE', value: foundryName }
      { name: 'CHAT_DEPLOYMENT', value: 'chat' }
      { name: 'COSMOS_ENDPOINT', value: cosmos.properties.documentEndpoint }
      { name: 'RISK_SCORING_URI', value: riskScoringUri }
      { name: 'REQUIRE_HUMAN_FOR_ALL', value: 'false' }
    ] }
  }
}
// Platform authentication for the review endpoint; queue triggers are unaffected.
resource fnAuth 'Microsoft.Web/sites/config@2024-04-01' = {
  parent: fn
  name: 'authsettingsV2'
  properties: {
    platform: { enabled: true }
    globalValidation: { requireAuthentication: true, unauthenticatedClientAction: 'Return401' }
    identityProviders: { azureActiveDirectory: {
      enabled: true
      registration: { clientId: reviewApiClientId, openIdIssuer: '${environment().authentication.loginEndpoint}${tenant().tenantId}/v2.0' }
      validation: { allowedAudiences: [ 'api://${reviewApiClientId}' ] }
    } }
  }
}

// ------------------------------------------------------------------ roles, each scoped to one resource
resource fnPkg 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(fnStorage.id, fnId.id, roles.blobOwner)
  scope: fnStorage
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobOwner) }
}
resource fnDocs 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(docs.id, fnId.id, roles.blobReader)
  scope: docs
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobReader) }
}
resource fnRecv 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(sb.id, fnId.id, roles.sbReceiver)
  scope: sb
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.sbReceiver) }
}
resource fnSend 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(sb.id, fnId.id, roles.sbSender)
  scope: sb
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.sbSender) }
}
resource fnOpenAI 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, fnId.id, roles.openAiUser)
  scope: foundry
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser) }
}
resource fnDocIntel 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, fnId.id, roles.cognitiveServicesUser)
  scope: foundry
  properties: { principalId: fnId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.cognitiveServicesUser) }
}
resource fnCosmos 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-11-15' = {
  parent: cosmos
  name: guid(db.id, fnId.id, 'data-contributor')
  properties: { principalId: fnId.properties.principalId, scope: '${cosmos.id}/dbs/claims'
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002' }
}

// ------------------------------------------------------------------ intake: new FNOL blobs -> claims-intake
resource topic 'Microsoft.EventGrid/systemTopics@2025-02-15' = {
  name: 'egt-claims-${suffix}'
  location: location
  tags: tags
  identity: { type: 'SystemAssigned' }
  properties: { source: docs.id, topicType: 'Microsoft.Storage.StorageAccounts' }
}
resource topicSend 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(sb.id, topic.id, roles.sbSender)
  scope: sb
  properties: { principalId: topic.identity.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.sbSender) }
}
resource intake 'Microsoft.EventGrid/systemTopics/eventSubscriptions@2025-02-15' = {
  parent: topic
  name: 'fnol-to-intake'
  dependsOn: [ topicSend, intakeQueue ]
  properties: {
    filter: { includedEventTypes: [ 'Microsoft.Storage.BlobCreated' ], subjectBeginsWith: '/blobServices/default/containers/fnol/' }
    deliveryWithResourceIdentity: {
      identity: { type: 'SystemAssigned' }
      destination: { endpointType: 'ServiceBusQueue', properties: { resourceId: '${sb.id}/queues/claims-intake' } }
    }
  }
}
resource intakeQueue 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' = {
  parent: sb
  name: 'claims-intake'
  properties: { maxDeliveryCount: 5, lockDuration: 'PT1M', deadLetteringOnMessageExpiration: true }
}

output functionApp string = fn.name
output serviceBus string = '${sb.name}.servicebus.windows.net'
output intakeContainer string = '${docs.properties.primaryEndpoints.blob}fnol'
