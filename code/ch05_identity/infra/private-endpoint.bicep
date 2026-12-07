// Reusable module: a private endpoint for one PaaS resource, registered in
// one or more private DNS zones so the public host name resolves privately.
param name string
param location string
param subnetId string
param targetId string
@description('Sub-resource, e.g. account (Foundry), blob, vault, searchService.')
param groupId string
@description('Resource IDs of the private DNS zones to register in.')
param dnsZoneIds array

resource pe 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: name
  location: location
  properties: {
    subnet: { id: subnetId }
    privateLinkServiceConnections: [
      {
        name: name
        properties: {
          privateLinkServiceId: targetId
          groupIds: [ groupId ]
        }
      }
    ]
  }
}

resource zoneGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  parent: pe
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [for (zoneId, i) in dnsZoneIds: {
      name: 'zone${i}'
      properties: { privateDnsZoneId: zoneId }
    }]
  }
}

output id string = pe.id
