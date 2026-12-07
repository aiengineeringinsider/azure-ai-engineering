// Chapter 10 lab: OpsPilot agent and the ops-mcp server on Container Apps, Cosmos DB for
// sessions, history, and long-term memory (vector-indexed), all keyless. Reuses the
// Chapter 6 Container Apps environment and registry and the Chapter 7 Foundry resource.
param location string = resourceGroup().location
param suffix string = uniqueString(resourceGroup().id)
param foundryName string
param foundryProject string
param acrName string
param agentImage string
param mcpImage string
param environmentName string = 'cae-ch06'
@description('Client ID of the app registration that represents the OpsPilot API (users sign in to it)')
param agentApiClientId string
@description('Application ID URI of the ops-mcp app registration, api://<application (client) ID>')
param mcpAudience string
@description('Role definition ID of "Foundry User" (formerly "Azure AI User"); deploy.sh looks it up by name')
param foundryUserRoleId string
param embedDimensions int = 1536

var tags = { project: 'aibook', workload: 'ch10-agent' }
var roles = {
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
}

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = { name: foundryName }
resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = { name: acrName }
resource env 'Microsoft.App/managedEnvironments@2025-01-01' existing = { name: environmentName }

// ------------------------------------------------------------------ Cosmos DB
resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' = {
  name: 'cosmos-agent-${suffix}'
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
  name: 'agents'
  properties: { resource: { id: 'agents' } }
}
// Conversation turns, written by Agent Framework's CosmosHistoryProvider
resource history 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-11-15' = {
  parent: db
  name: 'history'
  properties: { resource: {
    id: 'history'
    partitionKey: { paths: [ '/session_id' ], kind: 'Hash' }
    defaultTtl: 7776000                           // 90 days
  } }
}
// Serialized AgentSession (state, pending approvals); short-lived
resource sessions 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-11-15' = {
  parent: db
  name: 'sessions'
  properties: { resource: {
    id: 'sessions'
    partitionKey: { paths: [ '/id' ], kind: 'Hash' }
    defaultTtl: 604800                            // 7 days
  } }
}
// Semantic and episodic memory per user, with a vector index for recall
resource memories 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-11-15' = {
  parent: db
  name: 'memories'
  properties: { resource: {
    id: 'memories'
    partitionKey: { paths: [ '/user_id' ], kind: 'Hash' }
    defaultTtl: -1                                // on, per-item TTL allowed; no default expiry
    vectorEmbeddingPolicy: { vectorEmbeddings: [
      { path: '/embedding', dataType: 'float32', distanceFunction: 'cosine', dimensions: embedDimensions }
    ] }
    indexingPolicy: {
      indexingMode: 'consistent'
      includedPaths: [ { path: '/*' } ]
      excludedPaths: [ { path: '/embedding/*' }, { path: '/"_etag"/?' } ]
      vectorIndexes: [ { path: '/embedding', type: 'quantizedFlat' } ]
    }
  } }
}

// ------------------------------------------------------------------ identities and roles
resource agentId 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-opspilot'
  location: location
  tags: tags
}
resource mcpId 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-ops-mcp'
  location: location
  tags: tags
}
resource agentPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, agentId.id, roles.acrPull)
  scope: acr
  properties: { principalId: agentId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull) }
}
resource mcpPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, mcpId.id, roles.acrPull)
  scope: acr
  properties: { principalId: mcpId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull) }
}
// The agent calls models through the project endpoint (Foundry User) and embeddings
// through the v1 OpenAI endpoint (Cognitive Services OpenAI User).
resource agentFoundry 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, agentId.id, foundryUserRoleId)
  scope: foundry
  properties: { principalId: agentId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUserRoleId) }
}
resource agentOpenAI 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, agentId.id, roles.openAiUser)
  scope: foundry
  properties: { principalId: agentId.properties.principalId, principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser) }
}
resource agentCosmos 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-11-15' = {
  parent: cosmos
  name: guid(db.id, agentId.id, 'data-contributor')
  properties: {
    principalId: agentId.properties.principalId
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002'
    scope: '${cosmos.id}/dbs/agents'
  }
}
// ops-mcp gets no data roles here: its backend (the ITSM system) is outside this template.

// ------------------------------------------------------------------ ops-mcp
var mcpFqdn = 'ca-ops-mcp.${env.properties.defaultDomain}'
resource mcpApp 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-ops-mcp'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${mcpId.id}': {} } }
  dependsOn: [ mcpPull ]
  properties: {
    environmentId: env.id
    configuration: {
      activeRevisionsMode: 'Single'
      // External so Foundry Agent Service (basic setup) can reach it; with a standard
      // setup and VNet injection, set external: false on a dedicated MCP subnet.
      ingress: { external: true, targetPort: 8000, transport: 'http', allowInsecure: false }
      registries: [ { server: acr.properties.loginServer, identity: mcpId.id } ]
    }
    template: {
      containers: [ {
        name: 'mcp'
        image: mcpImage
        command: [ 'uvicorn', '--factory', 'ch10_agents.mcp_server.server:create_app', '--host', '0.0.0.0', '--port', '8000' ]
        env: [
          { name: 'AZURE_TENANT_ID', value: tenant().tenantId }
          { name: 'OPS_MCP_AUDIENCE', value: mcpAudience }
          { name: 'OPS_MCP_PUBLIC_URL', value: 'https://${mcpFqdn}' }
          { name: 'AZURE_CLIENT_ID', value: mcpId.properties.clientId }
        ]
        resources: { cpu: json('0.5'), memory: '1Gi' }
        probes: [
          { type: 'Liveness', httpGet: { path: '/healthz', port: 8000 } }
          { type: 'Readiness', httpGet: { path: '/healthz', port: 8000 } }
        ]
      } ]
      scale: { minReplicas: 1, maxReplicas: 5 }  // stateless HTTP: any replica serves any call
    }
  }
}

// ------------------------------------------------------------------ OpsPilot agent API
resource agentApp 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-opspilot'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${agentId.id}': {} } }
  dependsOn: [ agentPull ]
  properties: {
    environmentId: env.id
    configuration: {
      activeRevisionsMode: 'Multiple'
      ingress: { external: true, targetPort: 8000, transport: 'auto' }
      registries: [ { server: acr.properties.loginServer, identity: agentId.id } ]
    }
    template: {
      containers: [ {
        name: 'agent'
        image: agentImage
        command: [ 'uvicorn', 'ch10_agents.agent_app:app', '--host', '0.0.0.0', '--port', '8000' ]
        env: [
          { name: 'AZURE_CLIENT_ID', value: agentId.properties.clientId }
          { name: 'FOUNDRY_RESOURCE', value: foundryName }
          { name: 'FOUNDRY_PROJECT', value: foundryProject }
          { name: 'CHAT_DEPLOYMENT', value: 'chat' }
          { name: 'EMBED_DEPLOYMENT', value: 'embed' }
          { name: 'COSMOS_ENDPOINT', value: cosmos.properties.documentEndpoint }
          { name: 'OPS_MCP_URL', value: 'https://${mcpFqdn}/mcp' }
          { name: 'OPS_MCP_AUDIENCE', value: mcpAudience }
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
        rules: [ { name: 'http', http: { metadata: { concurrentRequests: '10' } } } ]
      }
    }
  }
}

resource agentAuth 'Microsoft.App/containerApps/authConfigs@2025-01-01' = {
  parent: agentApp
  name: 'current'
  properties: {
    platform: { enabled: true }
    globalValidation: { unauthenticatedClientAction: 'Return401', excludedPaths: [ '/healthz' ] }
    identityProviders: {
      azureActiveDirectory: {
        enabled: true
        registration: { clientId: agentApiClientId, openIdIssuer: '${environment().authentication.loginEndpoint}${tenant().tenantId}/v2.0' }
        validation: { allowedAudiences: [ 'api://${agentApiClientId}' ] }
      }
    }
  }
}

output agentUrl string = 'https://${agentApp.properties.configuration.ingress.fqdn}'
output mcpUrl string = 'https://${mcpFqdn}/mcp'
output agentPrincipalId string = agentId.properties.principalId
output cosmosEndpoint string = cosmos.properties.documentEndpoint
