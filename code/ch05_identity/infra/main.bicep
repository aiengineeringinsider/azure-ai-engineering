// Lab 5 network and identity: a spoke VNet, private endpoints with private DNS
// for Foundry, Blob, and Key Vault, a user-assigned managed identity with
// data-plane roles, and a VNet-integrated Container Apps environment running
// the keyless FastAPI app. Public network access to the PaaS services is off.
//
//   az deployment group create -g rg-aibook-dev -f main.bicep \
//     -p foundryName=<name> storageName=<name> keyVaultName=<name> image=<acr>/keyless-api:1
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param foundryName string
param storageName string
param keyVaultName string
@description('Name of the Azure Container Registry that holds the image (Chapter 6).')
param acrName string
@description('Image reference, e.g. myacr.azurecr.io/keyless-api:1')
param image string
param chatDeployment string = 'gpt-5-mini'
param vnetCidr string = '10.20.0.0/16'

// ---------------------------------------------------------------- existing PaaS resources
resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = { name: foundryName }
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = { name: storageName }
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = { name: keyVaultName }
resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = { name: acrName }

// ---------------------------------------------------------------- network
resource nsgPe 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-pe'
  location: location
  properties: {
    securityRules: [
      {
        name: 'allow-https-from-apps'
        properties: {
          priority: 100, direction: 'Inbound', access: 'Allow', protocol: 'Tcp'
          sourceAddressPrefix: cidrSubnet(vnetCidr, 23, 0), sourcePortRange: '*'
          destinationAddressPrefix: '*', destinationPortRange: '443'
        }
      }
      {
        name: 'deny-other-vnet-inbound'
        properties: {
          priority: 4000, direction: 'Inbound', access: 'Deny', protocol: '*'
          sourceAddressPrefix: 'VirtualNetwork', sourcePortRange: '*'
          destinationAddressPrefix: '*', destinationPortRange: '*'
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-aibook'
  location: location
  properties: {
    addressSpace: { addressPrefixes: [ vnetCidr ] }
    subnets: [
      {
        name: 'snet-apps'                                   // 10.20.0.0/23
        properties: {
          addressPrefix: cidrSubnet(vnetCidr, 23, 0)
          delegations: [ { name: 'aca', properties: { serviceName: 'Microsoft.App/environments' } } ]
        }
      }
      {
        name: 'snet-pe'                                     // 10.20.2.0/24
        properties: {
          addressPrefix: cidrSubnet(vnetCidr, 24, 2)
          networkSecurityGroup: { id: nsgPe.id }
          privateEndpointNetworkPolicies: 'Enabled'         // let the NSG apply to PEs
        }
      }
    ]
  }
}

// ---------------------------------------------------------------- private DNS zones
var zoneNames = [
  'privatelink.cognitiveservices.azure.com'   // Foundry resource (cognitiveservices host)
  'privatelink.openai.azure.com'              // *.openai.azure.com host
  'privatelink.services.ai.azure.com'         // *.services.ai.azure.com host (projects)
  'privatelink.blob.${environment().suffixes.storage}'
  'privatelink.vaultcore.azure.net'
]

resource zones 'Microsoft.Network/privateDnsZones@2024-06-01' = [for z in zoneNames: {
  name: z
  location: 'global'
}]

resource links 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [for (z, i) in zoneNames: {
  parent: zones[i]
  name: 'link-vnet-aibook'
  location: 'global'
  properties: {
    virtualNetwork: { id: vnet.id }
    registrationEnabled: false
  }
}]

var peSubnetId = vnet.properties.subnets[1].id

module peFoundry 'private-endpoint.bicep' = {
  name: 'pe-foundry'
  params: {
    name: 'pe-${foundryName}', location: location, subnetId: peSubnetId
    targetId: foundry.id, groupId: 'account'
    dnsZoneIds: [ zones[0].id, zones[1].id, zones[2].id ]
  }
}
module peBlob 'private-endpoint.bicep' = {
  name: 'pe-blob'
  params: {
    name: 'pe-${storageName}-blob', location: location, subnetId: peSubnetId
    targetId: storage.id, groupId: 'blob', dnsZoneIds: [ zones[3].id ]
  }
}
module peVault 'private-endpoint.bicep' = {
  name: 'pe-vault'
  params: {
    name: 'pe-${keyVaultName}', location: location, subnetId: peSubnetId
    targetId: vault.id, groupId: 'vault', dnsZoneIds: [ zones[4].id ]
  }
}

// ---------------------------------------------------------------- identity and data-plane roles
resource appId 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-keyless-api'
  location: location
}

var roles = {
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'      // Cognitive Services OpenAI User
  blobReader: '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'      // Storage Blob Data Reader
  secretsUser: '4633458b-17de-408a-b874-0445c86b69e6'     // Key Vault Secrets User
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'         // AcrPull
}

resource raAcr 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: acr
  name: guid(acr.id, appId.id, roles.acrPull)
  properties: {
    principalId: appId.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
  }
}

resource raOpenAi 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: foundry
  name: guid(foundry.id, appId.id, roles.openAiUser)
  properties: {
    principalId: appId.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser)
  }
}
resource raBlob 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage
  name: guid(storage.id, appId.id, roles.blobReader)
  properties: {
    principalId: appId.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobReader)
  }
}
resource raVault 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: vault
  name: guid(vault.id, appId.id, roles.secretsUser)
  properties: {
    principalId: appId.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.secretsUser)
  }
}

// ---------------------------------------------------------------- Container Apps
resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: 'cae-aibook'
  location: location
  properties: {
    vnetConfiguration: {
      infrastructureSubnetId: vnet.properties.subnets[0].id
      internal: true                                       // no public ingress
    }
    workloadProfiles: [ { name: 'Consumption', workloadProfileType: 'Consumption' } ]
  }
}

resource app 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-keyless-api'
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${appId.id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      ingress: { external: true, targetPort: 8000, transport: 'auto' }  // external to the VNet only (env is internal)
      registries: [ { server: acr.properties.loginServer, identity: appId.id } ]  // pull with the UAMI, no admin user
    }
    template: {
      containers: [
        {
          name: 'api'
          image: image
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'AZURE_CLIENT_ID', value: appId.properties.clientId }   // pin the UAMI
            { name: 'FOUNDRY_RESOURCE', value: foundryName }
            { name: 'CHAT_DEPLOYMENT', value: chatDeployment }
            { name: 'STORAGE_ACCOUNT_URL', value: storage.properties.primaryEndpoints.blob }
            { name: 'KEY_VAULT_URL', value: vault.properties.vaultUri }
          ]
          probes: [
            { type: 'Liveness', httpGet: { path: '/healthz', port: 8000 }, periodSeconds: 10 }
          ]
        }
      ]
      scale: { minReplicas: 0, maxReplicas: 3 }
    }
  }
  dependsOn: [ raOpenAi, raBlob, raVault, raAcr, peFoundry, peBlob, peVault ]
}

output appFqdn string = app.properties.configuration.ingress.fqdn
output identityClientId string = appId.properties.clientId
