// 原本を週1回取りに行くジョブ(裁定B135)。
//
// ジョブは、原本の置き場(infra/originals)に足すことと読むことだけができる。上書きも
// 削除もできない。公開中のアプリとは、環境とレジストリだけを共有する。
targetScope = 'subscription'

@description('ジョブとIDだけを置くリソースグループの名前')
param resourceGroupName string
param jobName string
param collectorIdentityName string
param watcherIdentityName string
param location string = 'japaneast'

@description('共有する Container Apps 環境のリソースID')
param environmentId string
param registryName string
param registryResourceGroup string
param originalsAccount string
param originalsResourceGroup string

@description('レジストリの中での、イメージの名前')
param imageName string

@description('イメージの `sha256:…`。タグは後から別の物を指しうるので使わない')
param imageDigest string

@description('見張りのワークフローの主体。`repo:<所有者>@<番号>/<リポジトリ>@<番号>:environment:originals-watch` の形')
param watchSubject string

@description('見張りの定期実行の一覧。`https://api.github.com/repos/…/workflows/originals-watch.yml/runs?event=schedule` の形')
param watchRunsUrl string

@description('予定(cron、UTC)。空なら手動でだけ動く')
param cronExpression string = ''

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
}
module identities 'identities.bicep' = {
  name: 'collector-identities'
  scope: rg
  params: {
    location: location
    collectorName: collectorIdentityName
    watcherName: watcherIdentityName
    watchSubject: watchSubject
  }
}
module pull 'pull.bicep' = {
  name: 'collector-pull'
  scope: resourceGroup(registryResourceGroup)
  params: { registryName: registryName, principalId: identities.outputs.collectorPrincipalId }
}
module store 'store-access.bicep' = {
  name: 'collector-store-access'
  scope: resourceGroup(originalsResourceGroup)
  params: { accountName: originalsAccount, principalId: identities.outputs.collectorPrincipalId }
}
module job 'job.bicep' = {
  name: 'collector-job'
  scope: rg
  params: {
    location: location
    jobName: jobName
    environmentId: environmentId
    image: '${registryName}.azurecr.io/${imageName}@${imageDigest}'
    registryServer: '${registryName}.azurecr.io'
    collectorId: identities.outputs.collectorId
    collectorClientId: identities.outputs.collectorClientId
    originalsAccount: originalsAccount
    watcherPrincipalId: identities.outputs.watcherPrincipalId
    cronExpression: cronExpression
    watchRunsUrl: watchRunsUrl
  }
  dependsOn: [pull, store]
}
output watcherClientId string = identities.outputs.watcherClientId
output jobId string = job.outputs.jobId
