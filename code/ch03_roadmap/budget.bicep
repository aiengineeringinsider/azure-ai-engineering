// Monthly budget for a learning subscription with actual and forecast alerts.
// Deploy:  az deployment sub create -l eastus -f budget.bicep \
//            -p amount=150 contactEmail=you@example.com startDate=2027-01-01
targetScope = 'subscription'

@description('Monthly budget in the billing currency.')
param amount int = 150

@description('Who receives the alerts.')
param contactEmail string

@description('First day of the budget period, yyyy-MM-01.')
param startDate string

resource budget 'Microsoft.Consumption/budgets@2024-08-01' = {
  name: 'learning-monthly'
  properties: {
    category: 'Cost'
    amount: amount
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: startDate
    }
    notifications: {
      actual50: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 50
        thresholdType: 'Actual'
        contactEmails: [ contactEmail ]
      }
      actual90: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 90
        thresholdType: 'Actual'
        contactEmails: [ contactEmail ]
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: [ contactEmail ]
      }
    }
  }
}
