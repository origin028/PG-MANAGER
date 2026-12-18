import 'package:flutter_test/flutter_test.dart';
import 'package:resident_app/core/data/app_data.dart';
import 'package:resident_app/core/network/token_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  test('logout removes the resident from storage and memory', () async {
    SharedPreferences.setMockInitialValues({'pg_verified_receipts': '[]', 'pg_payment_tx_1': '{}'});
    await AppData.saveResidentsToStorage();
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.containsKey('demo_residents'), isTrue);

    await TokenStorage.clear();
    for (final key in ['demo_residents', 'demo_admin_notifications', 'pg_verified_receipts', 'pg_payment_tx_1']) {
      expect(prefs.containsKey(key), isFalse, reason: key);
    }
    expect(AppData.residents, isEmpty);
    expect(AppData.currentResident, isEmpty);
  });
}
