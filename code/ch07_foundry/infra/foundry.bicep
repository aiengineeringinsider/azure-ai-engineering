// Chapter 7: a Foundry resource with a project, two model deployments, and a keyless
// project connection to Azure AI Search. Deploy:  az deployment group create -g $RG -f foundry.bicep -p name=<unique>
param location string = resourceGroup().location
param name string                                // also the custom subdomain
param projectName string = 'rag-chatbot'
param searchName string
param chatModel string = 'gpt-5-mini'
param chatModelVersion string                    // pin it: az cognitiveservices account list-models
param chatCapacity int = 50                      // x 1,000 TPM for most models

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: name
  location: location
  kind: 'AIServices'
  sku: { name: 'S0' }
  identity: { type: 'SystemAssigned' }
  properties: {
    customSubDomainName: name                    // required for Entra ID auth
    allowProjectManagement: true                 // Foundry resource (not classic hub)
    disableLocalAuth: true                       // keys off: Entra ID only
    publicNetworkAccess: 'Enabled'               // switch to Disabled with private endpoints (Chapter 5)
  }
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-06-01' = {
  parent: foundry
  name: projectName
  location: location
  identity: { type: 'SystemAssigned' }
  properties: { displayName: projectName, description: 'Enterprise RAG chatbot (Project 1)' }
}

resource chat 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: foundry
  name: 'chat'                                   // the name your code uses, stable across model upgrades
  sku: { name: 'GlobalStandard', capacity: chatCapacity }
  properties: {
    model: { format: 'OpenAI', name: chatModel, version: chatModelVersion }
    versionUpgradeOption: 'NoAutoUpgrade'        // upgrades go through evaluation (Chapter 13)
    raiPolicyName: 'Microsoft.DefaultV2'
  }
}

resource embed 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: foundry
  name: 'embed'
  dependsOn: [ chat ]                            // deployments on one account are created serially
  sku: { name: 'GlobalStandard', capacity: 100 }
  properties: {
    model: { format: 'OpenAI', name: 'text-embedding-3-large', version: '1' }
    versionUpgradeOption: 'NoAutoUpgrade'
  }
}

resource search 'Microsoft.Search/searchServices@2025-05-01' existing = { name: searchName }

// Project connection: agents and evaluations in this project can use the index
// with the project's managed identity. No key is stored.
resource searchConn 'Microsoft.CognitiveServices/accounts/projects/connections@2025-06-01' = {
  parent: project
  name: 'search-docs'
  properties: {
    category: 'CognitiveSearch'
    target: 'https://${searchName}.search.windows.net'
    authType: 'AAD'
    isSharedToAll: true
    metadata: { ApiType: 'Azure', ResourceId: search.id, location: location }
  }
}

output openaiBaseUrl string = 'https://${name}.openai.azure.com/openai/v1/'
output projectEndpoint string = 'https://${name}.services.ai.azure.com/api/projects/${projectName}'
output projectPrincipalId string = project.identity.principalId
