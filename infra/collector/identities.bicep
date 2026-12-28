// 取りに行くジョブのIDと、GitHubの見張りのID。どちらも鍵を持たない。
param location string
param collectorName string
param watcherName string
param watchSubject string
resource collector 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: collectorName
  location: location
}
resource watcher 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: watcherName
  location: location
}
resource trust 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = {
  parent: watcher
  name: 'github-watch'
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: watchSubject
    audiences: ['api://AzureADTokenExchange']
  }
}
output collectorId string = collector.id
output collectorClientId string = collector.properties.clientId
output collectorPrincipalId string = collector.properties.principalId
output watcherClientId string = watcher.properties.clientId
output watcherPrincipalId string = watcher.properties.principalId
