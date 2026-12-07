// Section 14.1: a zero-trust Foundry landing zone for Project 2.
// No public endpoint, no keys, agents injected into your VNet, private DNS, diagnostic
// logs to the workspace, and an immutable container for the audit trail.
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param prefix string
param logAnalyticsId string
@description('Days that audit records cannot be modified or deleted.')
param auditRetentionDays int = 2557          // seven years; set by your regulator, not by engineering
param vnetCidr string = '10.40.0.0/16'

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${prefix}-vnet'
  location: location
  properties: {
    addressSpace: { addressPrefixes: [ vnetCidr ] }
    subnets: [
      {
        name: 'agents'                            // dedicated to one Foundry resource
        properties: {
          addressPrefix: cidrSubnet(vnetCidr, 24, 0)
          delegations: [ { name: 'aca', properties: { serviceName: 'Microsoft.App/environments' } } ]
        }
      }
      {
        name: 'private-endpoints'
        properties: { addressPrefix: cidrSubnet(vnetCidr, 24, 1), privateEndpointNetworkPolicies: 'Enabled' }
      }
      {
        name: 'apps'                              // Container Apps environment for the API and worker
        properties: {
          addressPrefix: cidrSubnet(vnetCidr, 23, 1)
          delegations: [ { name: 'aca', properties: { serviceName: 'Microsoft.App/environments' } } ]
        }
      }
    ]
  }
}

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: '${prefix}-foundry'
  location: location
  kind: 'AIServices'
  sku: { name: 'S0' }
  identity: { type: 'SystemAssigned' }
  properties: {
    customSubDomainName: '${prefix}-foundry'
    allowProjectManagement: true
    disableLocalAuth: true                                  // Entra ID only
    publicNetworkAccess: 'Disabled'
    networkAcls: { defaultAction: 'Deny', bypass: 'AzureServices' }
    networkInjections: [
      {
        scenario: 'agent'
        subnetArmId: vnet.properties.subnets[0].id
        useMicrosoftManagedNetwork: false
      }
    ]
  }
}

var zones = [
  'privatelink.cognitiveservices.azure.com'
  'privatelink.openai.azure.com'
  'privatelink.services.ai.azure.com'
]

resource dns 'Microsoft.Network/privateDnsZones@2024-06-01' = [for z in zones: {
  name: z
  location: 'global'
}]

resource dnsLinks 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [for (z, i) in zones: {
  parent: dns[i]
  name: '${prefix}-link'
  location: 'global'
  properties: { registrationEnabled: false, virtualNetwork: { id: vnet.id } }
}]

resource pe 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: '${prefix}-foundry-pe'
  location: location
  properties: {
    subnet: { id: vnet.properties.subnets[1].id }
    privateLinkServiceConnections: [
      { name: 'account', properties: { privateLinkServiceId: foundry.id, groupIds: [ 'account' ] } }
    ]
  }
}

resource peDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  parent: pe
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [for (z, i) in zones: {
      name: replace(z, '.', '-')
      properties: { privateDnsZoneId: dns[i].id }
    }]
  }
}

// Control-plane and data-plane logs: Audit (key and config operations), RequestResponse
// (every call: caller, operation, status, latency; no prompt text), usage by deployment.
resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  scope: foundry
  name: 'to-workspace'
  properties: {
    workspaceId: logAnalyticsId
    logs: [
      { category: 'Audit', enabled: true }
      { category: 'RequestResponse', enabled: true }
      { category: 'AzureOpenAIRequestUsage', enabled: true }
    ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

// The audit trail: append blobs in a container with a locked time-based retention policy.
resource audit 'Microsoft.Storage/storageAccounts@2024-01-01' = {
  name: '${take(toLower(replace(prefix, '-', '')), 8)}aud${uniqueString(resourceGroup().id)}'
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_GRS' }
  properties: {
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    publicNetworkAccess: 'Disabled'
    supportsHttpsTrafficOnly: true
  }
}

resource auditBlob 'Microsoft.Storage/storageAccounts/blobServices@2024-01-01' = {
  parent: audit
  name: 'default'
  properties: { deleteRetentionPolicy: { enabled: true, days: 30 } }
}

resource auditContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2024-01-01' = {
  parent: auditBlob
  name: 'audit'
  properties: { publicAccess: 'None' }
}

resource worm 'Microsoft.Storage/storageAccounts/blobServices/containers/immutabilityPolicies@2024-01-01' = {
  parent: auditContainer
  name: 'default'
  properties: {
    immutabilityPeriodSinceCreationInDays: auditRetentionDays
    allowProtectedAppendWrites: true          // append blobs can grow; nothing can be changed or deleted
  }
}

output foundryId string = foundry.id
output foundryEndpoint string = 'https://${prefix}-foundry.cognitiveservices.azure.com/'
output auditAccount string = audit.name
output appsSubnetId string = vnet.properties.subnets[2].id
