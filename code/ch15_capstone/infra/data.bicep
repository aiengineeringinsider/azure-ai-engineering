// Capstone step 6: data services for the agent, private and keyless.
// AI Search (runbooks index), Cosmos DB (sessions, memory), Key Vault (audit HMAC key, tool secrets).
param location string = resourceGroup().location
param prefix string
param vnetName string = '${prefix}-vnet'
param workerPrincipalId string

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: vnetName }
var peSubnetId = '${vnet.id}/subnets/private-endpoints'

resource search 'Microsoft.Search/searchServices@2025-05-01' = {
  name: '${prefix}-search'
  location: location
  sku: { name: 'standard' }
  identity: { type: 'SystemAssigned' }
  properties: {
    replicaCount: 2
    partitionCount: 1
    publicNetworkAccess: 'disabled'
    disableLocalAuth: true
    semanticSearch: 'standard'
  }
}

resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' = {
  name: '${prefix}-cosmos'
  location: location
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    locations: [ { locationName: location, failoverPriority: 0, isZoneRedundant: true } ]
    disableLocalAuth: true
    publicNetworkAccess: 'Disabled'
    minimalTlsVersion: 'Tls12'
  }
}

resource kv 'Microsoft.KeyVault/vaults@2024-11-01' = {
  name: '${prefix}-kv'
  location: location
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enablePurgeProtection: true
    softDeleteRetentionInDays: 90
    publicNetworkAccess: 'Disabled'
  }
}

module searchPe 'pe.bicep' = {
  name: 'pe-search'
  params: { name: '${prefix}-search', location: location, subnetId: peSubnetId, vnetId: vnet.id, targetId: search.id
            groupId: 'searchService', zoneName: 'privatelink.search.windows.net' }
}
module cosmosPe 'pe.bicep' = {
  name: 'pe-cosmos'
  params: { name: '${prefix}-cosmos', location: location, subnetId: peSubnetId, vnetId: vnet.id, targetId: cosmos.id
            groupId: 'Sql', zoneName: 'privatelink.documents.azure.com' }
}
module kvPe 'pe.bicep' = {
  name: 'pe-kv'
  params: { name: '${prefix}-kv', location: location, subnetId: peSubnetId, vnetId: vnet.id, targetId: kv.id
            groupId: 'vault', zoneName: 'privatelink.vaultcore.azure.net' }
}

// Data-plane roles for the worker identity only (built-in role definition IDs).
var searchIndexDataReader = '1407120a-92aa-4202-b7e9-c0e197c71c8f'
var keyVaultSecretsUser = '4633458b-17de-408a-b874-0445c86b69e6'

resource readIndex 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: search
  name: guid(search.id, workerPrincipalId, searchIndexDataReader)
  properties: { principalId: workerPrincipalId, principalType: 'ServicePrincipal'
                roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', searchIndexDataReader) }
}

resource readSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: kv
  name: guid(kv.id, workerPrincipalId, keyVaultSecretsUser)
  properties: { principalId: workerPrincipalId, principalType: 'ServicePrincipal'
                roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsUser) }
}

resource cosmosData 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-11-15' = {
  parent: cosmos
  name: guid(cosmos.id, workerPrincipalId, 'data-contributor')
  properties: {
    principalId: workerPrincipalId
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002'
    scope: cosmos.id
  }
}

output searchEndpoint string = 'https://${search.name}.search.windows.net'
output cosmosEndpoint string = cosmos.properties.documentEndpoint
output keyVaultUri string = kv.properties.vaultUri
