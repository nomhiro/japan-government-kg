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

output defaultHostname string = site.outputs.defaultHostname
