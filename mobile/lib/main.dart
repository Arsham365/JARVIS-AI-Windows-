import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

const _device = MethodChannel('jarvis/device');

void main() => runApp(const JarvisApp());

class JarvisApp extends StatelessWidget {
  const JarvisApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: 'JARVIS AI',
      theme: ThemeData(
        useMaterial3: true,
        brightness: Brightness.dark,
        scaffoldBackgroundColor: const Color(0xFF080D18),
        colorScheme: ColorScheme.fromSeed(
          seedColor: const Color(0xFF54C8DE),
          brightness: Brightness.dark,
        ),
      ),
      home: const JarvisHomePage(),
    );
  }
}

class _ChatMessage {
  const _ChatMessage(this.text, {required this.fromJarvis});
  final String text;
  final bool fromJarvis;
}

class JarvisHomePage extends StatefulWidget {
  const JarvisHomePage({super.key});
  @override
  State<JarvisHomePage> createState() => _JarvisHomePageState();
}

class _JarvisHomePageState extends State<JarvisHomePage> {
  final _input = TextEditingController();
  final _scroll = ScrollController();
  final List<_ChatMessage> _messages = [
    const _ChatMessage(
      'سلام! من جارویس هستم. نسخه موبایل آزمایشی است؛ می‌توانی فرمان‌های محلی را امتحان کنی.',
      fromJarvis: true,
    ),
  ];

  bool _busy = false;
  bool _listening = false;
  String _status = 'آماده به کار';

  @override
  void dispose() {
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  String _normalize(String value) {
    const digits = {
      '۰': '0', '۱': '1', '۲': '2', '۳': '3', '۴': '4',
      '۵': '5', '۶': '6', '۷': '7', '۸': '8', '۹': '9',
    };
    var result = value.replaceAll('ي', 'ی').replaceAll('ك', 'ک').toLowerCase();
    digits.forEach((key, digit) => result = result.replaceAll(key, digit));
    return result.replaceAll(RegExp(r'\s+'), ' ').trim();
  }

  void _appendMessage(String text, {required bool fromJarvis}) {
    setState(() => _messages.add(_ChatMessage(text, fromJarvis: fromJarvis)));
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(
          _scroll.position.maxScrollExtent,
          duration: const Duration(milliseconds: 220),
          curve: Curves.easeOut,
        );
      }
    });
  }

  Future<void> _speak(String text) async {
    try {
      await _device.invokeMethod<bool>('speak', {'text': text});
    } on PlatformException {
      // Text-to-speech is optional.
    }
  }

  Future<void> _listen() async {
    if (_busy || _listening) return;
    setState(() {
      _listening = true;
      _status = 'در انتظار گفتار…';
    });
    try {
      final transcript = await _device.invokeMethod<String>('listen');
      if (!mounted) return;
      if (transcript != null && transcript.trim().isNotEmpty) {
        _input.text = transcript.trim();
        _input.selection = TextSelection.collapsed(offset: _input.text.length);
        setState(() => _status = 'گفتار دریافت شد');
      } else {
        setState(() => _status = 'گفتاری تشخیص داده نشد');
      }
    } on PlatformException catch (error) {
      if (!mounted) return;
      setState(() => _status = 'تشخیص صدا در دسترس نیست');
      _appendMessage(error.message ?? 'سرویس تشخیص گفتار فارسی روی این گوشی در دسترس نیست.', fromJarvis: true);
    } finally {
      if (mounted) setState(() => _listening = false);
    }
  }

  Future<void> _openPhoneDialer(String number) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: const Color(0xFF17243A),
        title: const Text('تأیید شماره‌گیری'),
        content: Text('شمارهٔ $number در برنامه تماس گوشی باز شود؟'),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('لغو'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('باز کردن شماره‌گیر'),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    try {
      await _device.invokeMethod<String>('dial', {'number': number});
      if (mounted) _reply('شماره‌گیر گوشی باز شد. برای شروع تماس، دکمه تماس را خودت بزن.');
    } on PlatformException catch (error) {
      if (mounted) _reply(error.message ?? 'باز کردن شماره‌گیر ناموفق بود.');
    }
  }

  Future<void> _pickDocument() async {
    try {
      final result = await _device.invokeMapMethod<String, dynamic>('pickFile');
      if (!mounted) return;
      final name = result?['name'] as String?;
      _reply(name == null || name.isEmpty
          ? 'فایلی انتخاب نشد.'
          : 'فایل «$name» انتخاب شد. محتوای آن هنوز خوانده یا برای هوش مصنوعی ارسال نشده است.');
    } on PlatformException catch (error) {
      if (mounted) _reply(error.message ?? 'انتخاب فایل ناموفق بود.');
    }
  }

  Future<void> _openApp(String appKey) async {
    try {
      final opened = await _device.invokeMethod<bool>('openApp', {'app': appKey});
      if (!mounted) return;
      _reply(opened == true
          ? 'درخواست باز کردن برنامه ارسال شد.'
          : 'این برنامه روی گوشی پیدا نشد یا اجازهٔ باز کردن آن وجود ندارد.');
    } on PlatformException catch (error) {
      if (mounted) _reply(error.message ?? 'باز کردن برنامه ناموفق بود.');
    }
  }

  void _reply(String text) {
    _appendMessage(text, fromJarvis: true);
    _speak(text);
    if (mounted) setState(() => _status = 'آماده به کار');
  }

  Future<void> _send() async {
    final raw = _input.text.trim();
    if (raw.isEmpty || _busy) return;
    _input.clear();
    _appendMessage(raw, fromJarvis: false);
    setState(() {
      _busy = true;
      _status = 'در حال بررسی فرمان…';
    });
    try {
      await _runLocalCommand(raw);
    } finally {
      if (mounted) {
        setState(() {
          _busy = false;
          _status = 'آماده به کار';
        });
      }
    }
  }

  Future<void> _runLocalCommand(String raw) async {
    final text = _normalize(raw);
    if (text.contains('ساعت')) {
      final now = TimeOfDay.now();
      final hour = now.hour.toString().padLeft(2, '0');
      final minute = now.minute.toString().padLeft(2, '0');
      _reply('الان ساعت ' + hour + ':' + minute + ' است.');
      return;
    }

    if (text.contains('انتخاب فایل') ||
        (text.contains('فایل') && (text.contains('باز کن') || text.contains('بازش کن')))) {
      await _pickDocument();
      return;
    }

    if (text.contains('تماس') || text.contains('زنگ بزن')) {
      final match = RegExp(r'\+?[0-9][0-9\s()\-]{5,}[0-9]').firstMatch(text);
      if (match == null) {
        _reply('برای نسخه آزمایشی موبایل، شماره را هم در فرمان بنویس؛ مثلاً «با 09120000000 تماس بگیر».');
        return;
      }
      final number = match.group(0)!.replaceAll(RegExp(r'[\s()\-]'), '');
      await _openPhoneDialer(number);
      return;
    }

    const appAliases = <String, String>{
      'chrome': 'chrome',
      'گوگل کروم': 'chrome',
      'کروم': 'chrome',
      'youtube': 'youtube',
      'یوتیوب': 'youtube',
      'تلگرام': 'telegram',
      'telegram': 'telegram',
      'نقشه': 'maps',
      'گوگل مپس': 'maps',
    };

    final asksToOpen = text.contains('باز کن') ||
        text.contains('اجرا کن') ||
        text.startsWith('open ') ||
        text.startsWith('launch ');
    if (asksToOpen) {
      for (final entry in appAliases.entries) {
        if (text.contains(entry.key)) {
          await _openApp(entry.value);
          return;
        }
      }
    }

    _reply(
      'این فرمان در نسخه موبایل آزمایشی هنوز فعال نیست. فعلاً ساعت، باز کردن چند برنامه پشتیبانی‌شده، انتخاب فایل و باز کردن شماره‌گیر را می‌توانی امتحان کنی. اتصال امن مغز هوش مصنوعی در مرحله بعد اضافه می‌شود.',
    );
  }

  @override
  Widget build(BuildContext context) {
    return Directionality(
      textDirection: TextDirection.rtl,
      child: Scaffold(
        body: SafeArea(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
            child: Column(
              children: [
                _buildHeader(),
                const SizedBox(height: 12),
                _buildVoiceStatus(),
                const SizedBox(height: 12),
                Expanded(child: _buildChat()),
                const SizedBox(height: 10),
                _buildComposer(),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildHeader() {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 17, vertical: 15),
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(20),
        gradient: const LinearGradient(
          begin: Alignment.topRight,
          end: Alignment.bottomLeft,
          colors: [Color(0xFF192944), Color(0xFF101A2D)],
        ),
        border: Border.all(color: const Color(0xFF334765)),
      ),
      child: Row(
        children: [
          Container(
            width: 43,
            height: 43,
            decoration: BoxDecoration(
              color: const Color(0xFF193E54),
              borderRadius: BorderRadius.circular(13),
              border: Border.all(color: const Color(0xFF55CDE1)),
            ),
            child: const Icon(Icons.bubble_chart_rounded, color: Color(0xFF8EEBFA)),
          ),
          const SizedBox(width: 12),
          const Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('JARVIS', style: TextStyle(fontSize: 21, letterSpacing: 3, fontWeight: FontWeight.w900)),
                SizedBox(height: 3),
                Text('PERSONAL AI  /  MOBILE', style: TextStyle(color: Color(0xFF7BD9EA), fontSize: 9, letterSpacing: 1.5, fontWeight: FontWeight.w800)),
              ],
            ),
          ),
          _StatusPill(text: _status),
        ],
      ),
    );
  }

  Widget _buildVoiceStatus() {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
      decoration: BoxDecoration(
        color: const Color(0xFF111D2F),
        borderRadius: BorderRadius.circular(17),
        border: Border.all(color: const Color(0xFF293B56)),
      ),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('VOICE INTERFACE', style: TextStyle(color: Color(0xFF7BD9EA), fontSize: 9, letterSpacing: 1.6, fontWeight: FontWeight.w900)),
                const SizedBox(height: 5),
                Text(_listening ? 'در انتظار صدای تو…' : 'مرکز فرمان موبایل', style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800)),
                const SizedBox(height: 4),
                const Text('نسخه آزمایشی اندروید · فرمان‌های محلی', style: TextStyle(color: Color(0xFF8FA4BF), fontSize: 10)),
              ],
            ),
          ),
          const SizedBox(width: 8),
          _VoiceBars(active: _listening),
        ],
      ),
    );
  }

  Widget _buildChat() {
    return Container(
      decoration: BoxDecoration(
        color: const Color(0xFF101827),
        borderRadius: BorderRadius.circular(19),
        border: Border.all(color: const Color(0xFF263750)),
      ),
      child: Column(
        children: [
          const Padding(
            padding: EdgeInsets.fromLTRB(16, 13, 16, 11),
            child: Row(
              children: [
                Icon(Icons.forum_rounded, color: Color(0xFF79DCEB), size: 18),
                SizedBox(width: 8),
                Text('گفت‌وگو', style: TextStyle(fontWeight: FontWeight.w800)),
                Spacer(),
                Text('LOCAL PREVIEW', style: TextStyle(color: Color(0xFF7BD9EA), fontSize: 8, letterSpacing: 1.2, fontWeight: FontWeight.w900)),
              ],
            ),
          ),
          const Divider(height: 1, color: Color(0xFF263750)),
          Expanded(
            child: ListView.builder(
              controller: _scroll,
              padding: const EdgeInsets.all(13),
              itemCount: _messages.length,
              itemBuilder: (context, index) {
                final message = _messages[index];
                return Align(
                  alignment: message.fromJarvis ? Alignment.centerRight : Alignment.centerLeft,
                  child: Container(
                    constraints: const BoxConstraints(maxWidth: 330),
                    margin: const EdgeInsets.only(bottom: 10),
                    padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 11),
                    decoration: BoxDecoration(
                      color: message.fromJarvis ? const Color(0xFF182944) : const Color(0xFF14394B),
                      borderRadius: BorderRadius.circular(14),
                      border: Border.all(color: message.fromJarvis ? const Color(0xFF405A7B) : const Color(0xFF2C728B)),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(message.fromJarvis ? 'JARVIS' : 'YOU', style: const TextStyle(color: Color(0xFF7BD9EA), fontSize: 9, letterSpacing: 1, fontWeight: FontWeight.w900)),
                        const SizedBox(height: 5),
                        Text(message.text, style: const TextStyle(fontSize: 12, height: 1.5)),
                      ],
                    ),
                  ),
                );
              },
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildComposer() {
    return Container(
      padding: const EdgeInsets.all(9),
      decoration: BoxDecoration(
        color: const Color(0xFF111B2B),
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: const Color(0xFF314761)),
      ),
      child: Row(
        children: [
          IconButton.filled(
            tooltip: 'صحبت با جارویس',
            onPressed: (_busy || _listening) ? null : _listen,
            style: IconButton.styleFrom(backgroundColor: const Color(0xFF167C99), foregroundColor: Colors.white),
            icon: Icon(_listening ? Icons.hearing_rounded : Icons.mic_rounded),
          ),
          const SizedBox(width: 6),
          Expanded(
            child: TextField(
              controller: _input,
              textDirection: TextDirection.rtl,
              textAlign: TextAlign.right,
              minLines: 1,
              maxLines: 3,
              style: const TextStyle(fontSize: 13),
              decoration: InputDecoration(
                hintText: 'فرمانت را برای جارویس بنویس…',
                hintStyle: const TextStyle(color: Color(0xFF7E91A8), fontSize: 12),
                filled: true,
                fillColor: const Color(0xFF0A1422),
                contentPadding: const EdgeInsets.symmetric(horizontal: 13, vertical: 11),
                border: OutlineInputBorder(borderRadius: BorderRadius.circular(13), borderSide: const BorderSide(color: Color(0xFF30445E))),
                enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(13), borderSide: const BorderSide(color: Color(0xFF30445E))),
                focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(13), borderSide: const BorderSide(color: Color(0xFF62D3E5))),
              ),
              onSubmitted: (_) => _send(),
            ),
          ),
          const SizedBox(width: 6),
          IconButton.filled(
            tooltip: 'ارسال فرمان',
            onPressed: _busy ? null : _send,
            style: IconButton.styleFrom(backgroundColor: const Color(0xFFB88A4A), foregroundColor: const Color(0xFF15110B)),
            icon: const Icon(Icons.arrow_upward_rounded),
          ),
        ],
      ),
    );
  }
}

class _StatusPill extends StatelessWidget {
  const _StatusPill({required this.text});
  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
      decoration: BoxDecoration(
        color: const Color(0xFF102E2E),
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: const Color(0xFF2F756B)),
      ),
      child: Text(text, style: const TextStyle(color: Color(0xFF9AE6D3), fontSize: 9, fontWeight: FontWeight.w800)),
    );
  }
}

class _VoiceBars extends StatelessWidget {
  const _VoiceBars({required this.active});
  final bool active;

  @override
  Widget build(BuildContext context) {
    final heights = active ? [12.0, 22.0, 34.0, 18.0, 29.0, 14.0, 25.0] : [6.0, 9.0, 13.0, 8.0, 12.0, 7.0, 5.0];
    return SizedBox(
      width: 85,
      height: 42,
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceEvenly,
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          for (final height in heights)
            AnimatedContainer(
              duration: const Duration(milliseconds: 180),
              width: 5,
              height: height,
              decoration: BoxDecoration(
                color: Color(0xFF69CDE1).withValues(alpha: active ? 0.95 : 0.55),
                borderRadius: BorderRadius.circular(5),
              ),
            ),
        ],
      ),
    );
  }
}
