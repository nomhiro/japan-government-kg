// 取得から公開までの自動化(docs/refresh.md)。
//
// 取得のジョブが週1回、法人番号と法令を取り、版を作り直すべきときにコンテナ(ACI)を
// 起動する。コンテナは、検査に合格した版を置き場に置く。GitHubは、合格した版を読み、
// 所有者の承認の後に、本番のアプリのイメージだけを替える。
//
// **コンテナは、作った時点で1度動く。** 台帳に依頼が無いか、済んだ依頼だけなら、何もせず
// 終わる。流す前に、2つのイメージをレジストリに置いておく。
//
// 流す人には、サブスクリプションの所有者の権限が要る(役割の割り当てを作るため)。
targetScope = 'subscription'

@description('新しく作るリソースグループの名前')
param resourceGroupName string
param location string = 'japaneast'
param builderName string = 'build-kg'
param jobName string = 'collect-public-sources'

@description('版の置き場を読み書きする人のオブジェクトID。共有キーは使えないので、この割り当てが要る')
param operatorPrincipalId string

@description('原本の置き場(infra/originals)')
param originalsAccount string
param originalsResourceGroup string

param registryName string
param registryResourceGroup string

@description('レジストリの中での、版づくりのイメージの名前')
param builderImageName string

@description('版づくりのイメージの `sha256:…`。タグは後から別の物を指しうるので使わない')
param builderImageDigest string

@description('レジストリの中での、取得のジョブのイメージの名前')
param collectorImageName string

@description('取得のジョブのイメージの `sha256:…`')
param collectorImageDigest string

@description('共有する Container Apps 環境のリソースID')
param environmentId string

@description('失敗を知らせる宛先(infra/collector が作ったアクショングループ)のリソースID')
param mailActionGroupId string

@description('見張りのID(infra/collector)のオブジェクトID')
param watcherPrincipalId string

@description('KGを配る Container App')
param appName string = 'jgkg'
param appResourceGroup string

@description('GitHubの主体の、environment より前の部分。`repo:<所有者>@<番号>/<リポジトリ>@<番号>` の形')
param githubSubject string

@description('取得の予定(cron、UTC)。空なら手動でだけ動く。動かすときは `0 21 * * 1`(火曜 06:00 JST)')
param cronExpression string = ''

var registryServer = '${registryName}.azurecr.io'

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
}
module identities 'identities.bicep' = {
  name: 'refresh-identities'
  scope: rg
  params: { location: location, githubSubject: githubSubject }
}
module store 'store.bicep' = {
  name: 'refresh-store'
  scope: rg
  params: {
    location: location
    operatorPrincipalId: operatorPrincipalId
    builderPrincipalId: identities.outputs.builderPrincipalId
    readerPrincipalIds: [
      identities.outputs.collectorPrincipalId
      identities.outputs.githubBuildsPrincipalId
      identities.outputs.githubReleasePrincipalId
    ]
  }
}
module originals 'originals-access.bicep' = {
  name: 'refresh-originals-access'
  scope: resourceGroup(originalsResourceGroup)
  params: {
    accountName: originalsAccount
    builderPrincipalId: identities.outputs.builderPrincipalId
    collectorPrincipalId: identities.outputs.collectorPrincipalId
  }
}
module builderPull '../collector/pull.bicep' = {
  name: 'refresh-builder-pull'
  scope: resourceGroup(registryResourceGroup)
  params: { registryName: registryName, principalId: identities.outputs.builderPrincipalId }
}
module collectorPull '../collector/pull.bicep' = {
  name: 'refresh-collector-pull'
  scope: resourceGroup(registryResourceGroup)
  params: { registryName: registryName, principalId: identities.outputs.collectorPrincipalId }
}
module push 'push.bicep' = {
  name: 'refresh-push'
  scope: resourceGroup(registryResourceGroup)
  params: { registryName: registryName, principalId: identities.outputs.githubReleasePrincipalId }
}
module app 'app-access.bicep' = {
  name: 'refresh-app-access'
  scope: resourceGroup(appResourceGroup)
  params: { appName: appName, principalId: identities.outputs.githubReleasePrincipalId }
}
module builder 'builder.bicep' = {
  name: 'refresh-builder'
  scope: rg
  params: {
    location: location
    name: builderName
    image: '${registryServer}/${builderImageName}@${builderImageDigest}'
    registryServer: registryServer
    identityId: identities.outputs.builderId
    identityClientId: identities.outputs.builderClientId
    originalsUrl: originals.outputs.blobUrl
    buildsUrl: store.outputs.blobUrl
    starterPrincipalId: identities.outputs.collectorPrincipalId
  }
  dependsOn: [builderPull]
}
module job 'job.bicep' = {
  name: 'refresh-job'
  scope: rg
  params: {
    location: location
    jobName: jobName
    environmentId: environmentId
    image: '${registryServer}/${collectorImageName}@${collectorImageDigest}'
    registryServer: registryServer
    collectorId: identities.outputs.collectorId
    collectorClientId: identities.outputs.collectorClientId
    originalsUrl: originals.outputs.blobUrl
    buildsUrl: store.outputs.blobUrl
    builderId: builder.outputs.id
    watcherPrincipalId: watcherPrincipalId
    mailActionGroupId: mailActionGroupId
    cronExpression: cronExpression
  }
  dependsOn: [collectorPull]
}
output githubBuildsClientId string = identities.outputs.githubBuildsClientId
output githubReleaseClientId string = identities.outputs.githubReleaseClientId
output buildsAccount string = store.outputs.accountName
output builderId string = builder.outputs.id
output jobId string = job.outputs.jobId
