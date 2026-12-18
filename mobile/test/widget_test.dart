import 'package:flutter_test/flutter_test.dart';
import 'package:jarvis_mobile/main.dart';

void main() {
  testWidgets('JARVIS mobile home screen renders', (tester) async {
    await tester.pumpWidget(const JarvisApp());
    expect(find.text('JARVIS'), findsOneWidget);
    expect(find.text('مرکز فرمان موبایل'), findsNothing);
    expect(find.text('گفت‌وگو'), findsOneWidget);
  });
}
