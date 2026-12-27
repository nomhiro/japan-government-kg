// 原本(取得したままのファイル)を置く、非公開の置き場。
//
// 公開中のアプリとはリソースグループを分け、削除のロックを掛ける。
// グループごと消す操作がロックで止まる。中身の上書きと削除は、ロックでは
// 防げない。版の保存と、取り込みの道具が上書きしないことで守る。
targetScope = 'subscription'

@description('原本だけを置くリソースグループの名前')
param resourceGroupName string

@description('置き場の地域')
param location string = 'japaneast'

@description('原本を読み書きする人のオブジェクトID。共有キーは使えないので、この割り当てが要る')
param operatorPrincipalId string

@description('予算の警告の額(課金の通貨。月額)。超えても止まらない。知らせるだけである')
param monthlyBudget int = 1500

@description('予算の開始日。月の1日であること')
param budgetStartDate string

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
}

module store 'store.bicep' = {
  name: 'originals-store'
  scope: rg
  params: {
    location: location
    operatorPrincipalId: operatorPrincipalId
    monthlyBudget: monthlyBudget
    budgetStartDate: budgetStartDate
  }
}

output storageAccountName string = store.outputs.storageAccountName
