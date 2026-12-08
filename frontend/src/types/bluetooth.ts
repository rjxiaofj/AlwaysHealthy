/**
 * Web Bluetooth 的最小类型声明。
 *
 * 本仓库的 tsconfig 没有引 lib.dom.webbluetooth，Web Bluetooth 至今仍是
 * 部分浏览器的实验特性，TypeScript 官方 lib 里也不带它。这里只声明本项目
 * 真正用到的那几个成员：requestDevice / gatt.connect / 服务与特征读取。
 * 不声明完整规范，因为剩下那一大堆接口一个都没用到。
 */

/** 心率测量的标准 GATT 服务与特征值。这两个字符串是规范里的固定名 */
export interface BluetoothServiceName {
  heart_rate: 'heart_rate'
}

export interface BluetoothRemoteCharacteristic {
  readValue: () => Promise<DataView>
}

export interface BluetoothRemoteService {
  getCharacteristic: (name: string) => Promise<BluetoothRemoteCharacteristic>
}

export interface BluetoothRemoteServer {
  getPrimaryService: (name: string) => Promise<BluetoothRemoteService>
}

export interface BluetoothDevice {
  id: string
  name: string | null
  gatt?: {
    connect: () => Promise<BluetoothRemoteServer>
    disconnect: () => void
  }
}

export interface BluetoothRequestOptions {
  filters: { services: string[] }[]
  optionalServices?: string[]
}

export interface Bluetooth {
  requestDevice: (options: BluetoothRequestOptions) => Promise<BluetoothDevice>
}