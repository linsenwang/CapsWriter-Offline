import Foundation
import Security

/// 主应用和键盘使用同一签名访问组，只共享本机的一个布尔值。
enum MicPreference {
    private static var query: [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "CapsWriter.Settings",
            kSecAttrAccount as String: "fastMic",
            kSecAttrAccessGroup as String: Bundle.main.object(forInfoDictionaryKey: "PreferenceGroup") as! String
        ]
    }

    static func read() -> Bool? {
        var request = query
        request[kSecReturnData as String] = true
        var item: CFTypeRef?
        guard SecItemCopyMatching(request as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data else { return nil }
        return data == Data([1])
    }

    static func save(_ enabled: Bool) -> Bool {
        let value = [kSecValueData as String: Data([enabled ? 1 : 0])]
        let result = SecItemUpdate(query as CFDictionary, value as CFDictionary)
        if result != errSecItemNotFound { return result == errSecSuccess }
        var item = query.merging(value) { _, new in new }
        item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    }
}
