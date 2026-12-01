// M2 引擎容器内自检：一条命令判断「引擎起没起、旗标对不对、端点通不通」。
//
// 给 M1 部署后使用，零第三方依赖，只用 dart:io / dart:convert。
// 为什么用 Dart 而不是 Python/curl：容器里为了跑引擎必然有 dart；
// 本机（M2 侧）没有 Python，写成 Python 就无法自测——不实测的东西不交付。
//
// 用法（在引擎包根目录，即含 pubspec.yaml 的那一层）：
//   dart run tools/m2-engine/deploy/selfcheck.dart
//   dart run tools/m2-engine/deploy/selfcheck.dart 8899
//   M2_ENGINE_PORT=8899 dart run tools/m2-engine/deploy/selfcheck.dart
//
// 退出码（注意：Dart 的 main 返回值不会成为进程退出码，必须显式 exit()）：
//   0 = 全部通过
//   1 = 有检查项失败（看 FAIL 行与末尾诊断）
//   2 = 连不上引擎（没起 / 端口不对 / 崩溃重启中 / 冷启动编译中）

import 'dart:convert';
import 'dart:io';

String base = '';
final List<String> passed = <String>[];
final List<List<String>> failed = <List<String>>[];

/// 容器内访问回环：显式 DIRECT，避免继承 http_proxy 反而连不上自己。
String _direct(Uri uri) => 'DIRECT';

void check(String name, bool ok, [String detail = '']) {
  if (ok) {
    passed.add(name);
    print('  PASS  $name');
  } else {
    failed.add(<String>[name, detail]);
    print('  FAIL  $name${detail.isEmpty ? '' : '  <- $detail'}');
  }
}

class Resp {
  Resp(this.status, this.body, this.error);
  final int? status;
  final Map<String, dynamic> body;
  final String error;
}

Future<Resp> call(
  HttpClient client,
  String method,
  String path, {
  Object? payload,
  int timeoutSeconds = 10,
}) async {
  try {
    final uri = Uri.parse('$base$path');
    final req = await client.openUrl(method, uri);
    req.headers.contentType = ContentType('application', 'json', charset: 'utf-8');
    if (payload != null) {
      req.write(jsonEncode(payload));
    }
    final resp = await req.close().timeout(Duration(seconds: timeoutSeconds));
    final raw = await resp.transform(utf8.decoder).join();
    Map<String, dynamic> body;
    try {
      final decoded = jsonDecode(raw);
      body = decoded is Map<String, dynamic> ? decoded : <String, dynamic>{'_raw': raw};
    } catch (_) {
      body = <String, dynamic>{'_raw': raw.length > 300 ? raw.substring(0, 300) : raw};
    }
    return Resp(resp.statusCode, body, '');
  } catch (e) {
    return Resp(null, <String, dynamic>{}, '$e');
  }
}

/// 最小可用输入：一段可用时间 + 一个周期任务，能排出至少一个 block。
/// `base_version` 是必填（漏了会 400 INVALID_ARGUMENT）——本脚本第一版就漏过，实测抓到。
Map<String, dynamic> generatePayload() => <String, dynamic>{
      'input': <String, dynamic>{
        'now': '2026-11-02T08:00:00+08:00',
        'horizon_start': '2026-11-02T08:00:00+08:00',
        'horizon_end': '2026-11-02T22:00:00+08:00',
        'base_version': 'selfcheck-v1',
        'timezone': 'Asia/Shanghai',
        'preferences': <String, dynamic>{
          'day_start_minute': 480,
          'day_end_minute': 1320,
          'minimum_block_minutes': 15,
        },
        'availability': <Map<String, dynamic>>[
          <String, dynamic>{
            'start_at': '2026-11-02T08:00:00+08:00',
            'end_at': '2026-11-02T12:00:00+08:00',
          }
        ],
        'demands': <Map<String, dynamic>>[
          <String, dynamic>{
            'task_id': 'selfcheck_task',
            'title': '自检任务',
            'task_kind': 'recurring',
            'target_duration_seconds': 1800,
          }
        ],
      }
    };

void printDiagnosis() {
  print('');
  print('诊断建议（按失败项定位到层）：');
  print('  - 连不上 /health        -> 引擎没起（pub 解析 / 编译 / 起服务失败），看 engine.log 末 30 行');
  print('  - service != m2-engine  -> 端口被别的进程占用，换 M2_ENGINE_PORT 或腾出端口');
  print('  - semantics 有 false    -> 引擎是旧进程（dart run 不热重载），重启再看');
  print('  - 业务端点 500          -> 引擎起来了但调度出错，把响应里的 error.code 回传 M2');
  print('  - blocks 为空           -> 输入被接受但没排出结果，回传完整响应给 M2');
}

Future<int> run(HttpClient client) async {
  print('== 1. 存活与版本 ==');
  final health = await call(client, 'GET', '/health');
  if (health.status == null) {
    print('  FAIL  连不上 /health：${health.error}');
    print('');
    print('诊断：引擎进程没起，或端口不对，或正在冷启动编译（首次 10-20 秒）。');
    print('  1) 看启动日志：tail -n 30 engine.log');
    print('  2) 确认端口：ss -lntp | grep $base');
    print('  3) 确认进程：ps aux | grep serve.dart');
    print('  4) 冷启动就等几秒再跑本脚本');
    return 2;
  }

  check('/health 返回 200', health.status == 200, '实际 ${health.status}');
  check(
    'service == m2-engine',
    health.body['service'] == 'm2-engine',
    '实际 ${health.body['service']} —— 端口可能被 Python 服务或别的进程占了',
  );

  final stamp = '${health.body['semantics_stamp'] ?? ''}';
  check('semantics_stamp 非空', stamp.isNotEmpty, '实际 "$stamp"');
  print('        semantics_stamp = ${stamp.isEmpty ? "(空)" : stamp}');

  final rawSemantics = health.body['semantics'];
  final semantics = rawSemantics is Map
      ? rawSemantics.map((k, v) => MapEntry('$k', v))
      : <String, dynamic>{};
  final falseKeys = semantics.entries.where((e) => e.value != true).map((e) => e.key).toList();
  check('semantics 至少 10 项', semantics.length >= 10, '实际 ${semantics.length} 项');
  check(
    'semantics 全为 true（有 false 即旧进程）',
    falseKeys.isEmpty,
    falseKeys.isEmpty ? '' : '为 false 的项：$falseKeys —— 必须重启引擎再看',
  );

  print('');
  print('== 2. 业务端点 ==');
  final gen = await call(client, 'POST', '/generate_schedule',
      payload: generatePayload(), timeoutSeconds: 30);
  final genOk = gen.status == 200;
  check('/generate_schedule 返回 200', genOk, '实际 ${gen.status} ${gen.body['error']}');

  List<dynamic> blocks = <dynamic>[];
  if (genOk) {
    final proposal = gen.body['proposal'];
    if (proposal is Map) {
      final b = proposal['blocks'];
      if (b is List) blocks = b;
    }
  }
  check('/generate_schedule 产出至少 1 个 block', blocks.isNotEmpty,
      'blocks 为空，检查 demands 是否被接受');

  if (genOk) {
    final proposal = gen.body['proposal'];
    // /validate_schedule 的壳级键是 input + proposal 并列：
    // 只传 proposal 会 400（缺少 input 对象）——本脚本第二版就漏过，实测抓到。
    final val = await call(client, 'POST', '/validate_schedule',
        payload: <String, dynamic>{
          'input': generatePayload()['input'],
          'proposal': proposal,
        },
        timeoutSeconds: 30);
    check('/validate_schedule 返回 200', val.status == 200,
        '实际 ${val.status} ${val.body['error']}');
    check(
      '/validate_schedule 判定 proposal 合法',
      val.body['valid'] == true,
      'valid=${val.body['valid']} violations=${val.body['violations']}',
    );
  }

  print('');
  print('== 3. 路由守卫 ==');
  final nf = await call(client, 'GET', '/definitely_not_a_route');
  check('未知路径返回 404', nf.status == 404, '实际 ${nf.status}');

  print('');
  final total = passed.length + failed.length;
  print('== 结果：$total 项，通过 ${passed.length}，失败 ${failed.length} ==');

  if (failed.isEmpty) {
    print('SELFCHECK OK');
    return 0;
  }
  printDiagnosis();
  return 1;
}

Future<void> main(List<String> args) async {
  final port = args.isNotEmpty
      ? args[0]
      : (Platform.environment['M2_ENGINE_PORT'] ?? '8787');
  base = 'http://127.0.0.1:$port';

  print('== M2 引擎自检  目标 $base ==');
  print('');

  final client = HttpClient()
    ..connectionTimeout = const Duration(seconds: 5)
    ..findProxy = _direct;

  int code;
  try {
    code = await run(client);
  } catch (e) {
    print('  FAIL  自检脚本自身异常：$e');
    code = 1;
  } finally {
    client.close(force: true);
  }

  // 必须显式 exit：Dart 的 main 返回值不会成为进程退出码。
  exit(code);
}
