// Capstone step 13: the edge. Front Door Premium with WAF in front of the agent API (reaching
// the internal Container Apps environment over Private Link), and API Management as the AI
// gateway in front of Foundry, with the Chapter 14 policy.
param location string = resourceGroup().location
param prefix string
param foundryName string = '${prefix}-foundry'
param containerAppsEnvId string
param appFqdn string                       // the agent API's internal FQDN
param publisherEmail string
param tenantId string = subscription().tenantId
param gatewayAppIdUri string               // audience that callers of the AI gateway must present

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = { name: foundryName }

// ---------------------------------------------------------------- AI gateway
resource apim 'Microsoft.ApiManagement/service@2024-05-01' = {
  name: '${prefix}-apim'
  location: location
  sku: { name: 'StandardV2', capacity: 1 }
  identity: { type: 'SystemAssigned' }
  properties: { publisherEmail: publisherEmail, publisherName: 'AI platform team' }
}

resource tenant 'Microsoft.ApiManagement/service/namedValues@2024-05-01' = {
  parent: apim
  name: 'tenant-id'
  properties: { displayName: 'tenant-id', value: tenantId }
}

resource audience 'Microsoft.ApiManagement/service/namedValues@2024-05-01' = {
  parent: apim
  name: 'gateway-app-id-uri'
  properties: { displayName: 'gateway-app-id-uri', value: gatewayAppIdUri }
}

resource foundryBackend 'Microsoft.ApiManagement/service/backends@2024-05-01' = {
  parent: apim
  name: 'foundry'
  properties: { protocol: 'http', url: 'https://${foundryName}.openai.azure.com/openai' }
}

resource safetyBackend 'Microsoft.ApiManagement/service/backends@2024-05-01' = {
  parent: apim
  name: 'content-safety'
  properties: { protocol: 'http', url: 'https://${foundryName}.cognitiveservices.azure.com' }
}

resource api 'Microsoft.ApiManagement/service/apis@2024-05-01' = {
  parent: apim
  name: 'foundry-openai'
  properties: {
    displayName: 'Foundry OpenAI v1'
    path: 'openai'
    protocols: [ 'https' ]
    subscriptionRequired: false                       // Entra ID tokens, validated by the policy
    serviceUrl: 'https://${foundryName}.openai.azure.com/openai'
  }
}

resource anyPost 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = {
  parent: api
  name: 'post-any'
  properties: { displayName: 'POST /*', method: 'POST', urlTemplate: '/*' }
}

resource policy 'Microsoft.ApiManagement/service/apis/policies@2024-05-01' = {
  parent: api
  name: 'policy'
  properties: { format: 'rawxml', value: loadTextContent('../../ch14_security/infra/apim-ai-gateway.xml') }
  dependsOn: [ tenant, audience, foundryBackend, safetyBackend ]
}

var cognitiveServicesUser = 'a97b65f3-24c7-4388-baec-2e87135dc908'
resource apimCallsFoundry 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: foundry
  name: guid(foundry.id, apim.id, cognitiveServicesUser)
  properties: { principalId: apim.identity.principalId, principalType: 'ServicePrincipal'
                roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', cognitiveServicesUser) }
}

// ---------------------------------------------------------------- Front Door + WAF
resource waf 'Microsoft.Network/FrontDoorWebApplicationFirewallPolicies@2024-02-01' = {
  name: '${replace(prefix, '-', '')}waf'
  location: 'global'
  sku: { name: 'Premium_AzureFrontDoor' }
  properties: {
    policySettings: { enabledState: 'Enabled', mode: 'Prevention', requestBodyCheck: 'Enabled' }
    customRules: {
      rules: [
        {
          name: 'PerIpRateLimit'
          priority: 10
          ruleType: 'RateLimitRule'
          rateLimitDurationInMinutes: 1
          rateLimitThreshold: 120
          action: 'Block'
          matchConditions: [ { matchVariable: 'RequestUri', operator: 'Contains', matchValue: [ '/v1/' ] } ]
        }
      ]
    }
    managedRules: {
      managedRuleSets: [
        { ruleSetType: 'Microsoft_DefaultRuleSet', ruleSetVersion: '2.1', ruleSetAction: 'Block' }
        { ruleSetType: 'Microsoft_BotManagerRuleSet', ruleSetVersion: '1.1' }
      ]
    }
  }
}

resource afd 'Microsoft.Cdn/profiles@2024-09-01' = {
  name: '${prefix}-afd'
  location: 'global'
  sku: { name: 'Premium_AzureFrontDoor' }
}

resource endpoint 'Microsoft.Cdn/profiles/afdEndpoints@2024-09-01' = {
  parent: afd
  name: '${prefix}-agent'
  location: 'global'
  properties: { enabledState: 'Enabled' }
}

resource origins 'Microsoft.Cdn/profiles/originGroups@2024-09-01' = {
  parent: afd
  name: 'agent-api'
  properties: {
    loadBalancingSettings: { sampleSize: 4, successfulSamplesRequired: 3 }
    healthProbeSettings: { probePath: '/healthz', probeProtocol: 'Https', probeRequestType: 'GET', probeIntervalInSeconds: 30 }
  }
}

resource origin 'Microsoft.Cdn/profiles/originGroups/origins@2024-09-01' = {
  parent: origins
  name: 'container-app'
  properties: {
    hostName: appFqdn
    originHostHeader: appFqdn
    httpsPort: 443
    enforceCertificateNameCheck: true
    sharedPrivateLinkResource: {                       // approve the connection on the environment once
      privateLink: { id: containerAppsEnvId }
      groupId: 'managedEnvironments'
      privateLinkLocation: location
      requestMessage: 'Front Door to agent API'
    }
  }
}

resource route 'Microsoft.Cdn/profiles/afdEndpoints/routes@2024-09-01' = {
  parent: endpoint
  name: 'api'
  properties: {
    originGroup: { id: origins.id }
    supportedProtocols: [ 'Https' ]
    patternsToMatch: [ '/*' ]
    forwardingProtocol: 'HttpsOnly'
    httpsRedirect: 'Enabled'
    linkToDefaultDomain: 'Enabled'
  }
  dependsOn: [ origin ]
}

resource security 'Microsoft.Cdn/profiles/securityPolicies@2024-09-01' = {
  parent: afd
  name: 'waf'
  properties: {
    parameters: {
      type: 'WebApplicationFirewall'
      wafPolicy: { id: waf.id }
      associations: [ { domains: [ { id: endpoint.id } ], patternsToMatch: [ '/*' ] } ]
    }
  }
}

output edgeHost string = endpoint.properties.hostName
output gatewayUrl string = '${apim.properties.gatewayUrl}/openai'
