import 'package:flutter_test/flutter_test.dart';
import 'package:admin_app/core/data/app_data.dart';
import 'package:admin_app/core/network/token_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  test('saved residents never contain Aadhaar or PAN, and logout removes every trace', () async {
    SharedPreferences.setMockInitialValues({'admin_owner_name': 'Owner A', 'demo_rooms': '[]'});
    AppData.residents = [
      {'name': 'Asha', 'aadhaar_number': '1111 2222 3333', 'pan_number': 'ABCDE1234F'},
    ];
    await AppData.saveResidentsToStorage();
    final prefs = await SharedPreferences.getInstance();
    final saved = prefs.getString('demo_residents')!;
    expect(saved, contains('Asha'));
    expect(saved, isNot(contains('1111 2222 3333')));
    expect(saved, isNot(contains('ABCDE1234F')));

    await TokenStorage.clear();
    for (final key in ['demo_residents', 'demo_admin_notifications', 'demo_rooms', 'admin_owner_name']) {
      expect(prefs.containsKey(key), isFalse, reason: key);
    }
    expect(AppData.residents, isEmpty);
    expect(AppData.rooms, isEmpty);
  });
}
