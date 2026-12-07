// Section 14.2: guardrails on the platform itself, enforced by Azure Policy at deployment.
// 1. a custom deny: Foundry resources must use Entra ID only and no public network access;
// 2. the built-in "Foundry model deployments should only use approved models" policy,
//    whose definition ID deploy.sh looks up by display name and passes in.
targetScope = 'subscription'

param approvedModelsPolicyId string
param allowedPublishers array = [ 'OpenAI' ]
param allowedAssetIds array = [
  'azureml://registries/azure-openai/models/gpt-5-mini/'
  'azureml://registries/azure-openai/models/text-embedding-3-large/'
]
@allowed([ 'Audit', 'Deny' ])
param effect string = 'Deny'

resource lockdown 'Microsoft.Authorization/policyDefinitions@2023-04-01' = {
  name: 'foundry-private-entra-only'
  properties: {
    displayName: 'Foundry resources must disable local auth and public network access'
    policyType: 'Custom'
    mode: 'Indexed'
    parameters: {
      effect: { type: 'String', allowedValues: [ 'Audit', 'Deny', 'Disabled' ], defaultValue: 'Deny' }
    }
    policyRule: {
      if: {
        allOf: [
          { field: 'type', equals: 'Microsoft.CognitiveServices/accounts' }
          {
            anyOf: [
              { field: 'Microsoft.CognitiveServices/accounts/disableLocalAuth', notEquals: true }
              { field: 'Microsoft.CognitiveServices/accounts/publicNetworkAccess', notEquals: 'Disabled' }
            ]
          }
        ]
      }
      then: { effect: '[parameters(\'effect\')]' }
    }
  }
}

resource lockdownAssignment 'Microsoft.Authorization/policyAssignments@2024-04-01' = {
  name: 'foundry-private-entra'
  properties: {
    displayName: 'Foundry: private and Entra ID only'
    policyDefinitionId: lockdown.id
    parameters: { effect: { value: effect } }
    nonComplianceMessages: [ { message: 'Foundry resources must set disableLocalAuth=true and publicNetworkAccess=Disabled. See the platform security standard.' } ]
  }
}

resource modelsAssignment 'Microsoft.Authorization/policyAssignments@2024-04-01' = {
  name: 'foundry-approved-models'
  properties: {
    displayName: 'Foundry: approved models only'
    policyDefinitionId: approvedModelsPolicyId
    parameters: {
      effect: { value: effect }
      allowedPublishers: { value: allowedPublishers }
      allowedAssetIds: { value: allowedAssetIds }
    }
    nonComplianceMessages: [ { message: 'This model is not on the approved list. Request a model review (AI governance board).' } ]
  }
}
