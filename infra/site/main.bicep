// 公開する画面(静的サイト)の置き場。中身はCIが配る。
//
// 原本とも、APIとも、リソースグループを分ける。消しても、ほかに触れない。
targetScope = 'subscription'

@description('画面だけを置くリソースグループの名前')
param resourceGroupName string

@description('Static Web Apps の名前')
param siteName string

@description('管理情報を置く地域。静的ファイルは、ここに関係なく各地の拠点から配られる')
param location string = 'eastasia'

@description('CIが配信に使うIDの名前。空なら作らない')
param deployerIdentityName string = ''

@description('信頼するワークフローの主体。`gh api repos/<所有者>/<リポジトリ>/actions/oidc/customization/sub` の sub_claim_prefix に `:ref:refs/heads/main` を付ける')
param githubSubject string = ''

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
}

module site 'site.bicep' = {
  name: 'site'
  scope: rg
  params: {
    siteName: siteName
    location: location
  }
}

module deployer 'deployer.bicep' = if (!empty(deployerIdentityName)) {
  name: 'deployer'
  scope: rg
  params: {
    siteName: siteName
    location: location
    identityName: deployerIdentityName
    githubSubject: githubSubject
  }
  dependsOn: [site]
}

output deployerClientId string = empty(deployerIdentityName) ? '' : deployer!.outputs.clientId
output defaultHostname string = site.outputs.defaultHostname
