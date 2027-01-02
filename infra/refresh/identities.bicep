// 4つのID。どれも鍵を持たない。
param location string
param githubSubject string

resource builder 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'build-kg'
  location: location
}
resource collector 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'collect-public-sources'
  location: location
}
// GitHubの environment ごとに1つずつ。承認が要るのは `kg-release` だけなので、分ける
resource github 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = [
  for name in ['kg-builds', 'kg-release']: {
    name: 'github-${name}'
    location: location
  }
]
resource trust 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = [
  for (name, i) in ['kg-builds', 'kg-release']: {
    parent: github[i]
    name: name
    properties: {
      issuer: 'https://token.actions.githubusercontent.com'
      subject: '${githubSubject}:environment:${name}'
      audiences: ['api://AzureADTokenExchange']
    }
  }
]
output builderId string = builder.id
output builderClientId string = builder.properties.clientId
output builderPrincipalId string = builder.properties.principalId
output collectorId string = collector.id
output collectorClientId string = collector.properties.clientId
output collectorPrincipalId string = collector.properties.principalId
output githubBuildsClientId string = github[0].properties.clientId
output githubBuildsPrincipalId string = github[0].properties.principalId
output githubReleaseClientId string = github[1].properties.clientId
output githubReleasePrincipalId string = github[1].properties.principalId
