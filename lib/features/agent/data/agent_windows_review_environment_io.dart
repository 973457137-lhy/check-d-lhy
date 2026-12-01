import 'dart:io';

Map<String, String> get windowsReviewEnvironment =>
    Platform.isWindows ? Platform.environment : const {};
