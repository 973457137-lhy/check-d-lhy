import 'dart:js_interop';
import 'dart:ui' show SemanticsHitTestBehavior;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:web/web.dart' as web;

Widget platformAgentComposer(TextField field) =>
    defaultTargetPlatform == TargetPlatform.windows
    ? _WindowsWebComposer(field: field, key: field.key)
    : field;

// Windows IMEs replace the whole provisional word on every keystroke. Keep
// the visible editor and its composing range in the same browser textarea.
class _WindowsWebComposer extends StatefulWidget {
  const _WindowsWebComposer({required this.field, super.key});
  final TextField field;

  @override
  State<_WindowsWebComposer> createState() => _WindowsWebComposerState();
}

class _WindowsWebComposerState extends State<_WindowsWebComposer> {
  final _focus = FocusNode();
  final _events = web.AbortController();
  web.HTMLTextAreaElement? _editor;
  web.ResizeObserver? _resize;
  double _height = 24;
  int? _compositionStart;
  int _compositionLength = 0;
  bool _readingBrowser = false;

  TextEditingController get _controller => widget.field.controller!;

  @override
  void initState() {
    super.initState();
    _controller.addListener(_applyExternalEdit);
  }

  @override
  void didUpdateWidget(_WindowsWebComposer oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.field.controller != _controller) {
      oldWidget.field.controller!.removeListener(_applyExternalEdit);
      _controller.addListener(_applyExternalEdit);
      _applyExternalEdit();
    }
  }

  void _create(Object element) {
    if (!mounted) return;
    final editor = _editor = element as web.HTMLTextAreaElement;
    editor
      ..rows = 1
      ..maxLength = widget.field.maxLength!
      ..tabIndex = 0
      ..value = _controller.text
      ..setAttribute('aria-label', widget.field.decoration!.labelText!);
    editor.style.cssText = '''
      width: 100%; height: auto; box-sizing: border-box; display: block;
      field-sizing: content; margin: 0; padding: 0; border: 0; outline: 0;
      resize: none; background: transparent; overflow-y: auto;
      font-family: Roboto, "Microsoft YaHei", sans-serif;
    ''';
    _styleEditor();
    final options = web.AddEventListenerOptions(signal: _events.signal);
    void listen(String type, void Function(web.Event event) listener) {
      editor.addEventListener(type, listener.toJS, options);
    }

    listen('focus', (_) => _focus.requestFocus());
    listen('blur', (_) {
      _compositionStart = null;
      _readEditor();
      if (_focus.hasPrimaryFocus) _focus.unfocus();
    });
    listen('compositionstart', (_) {
      _compositionStart = editor.selectionStart;
      _compositionLength = 0;
    });
    listen('compositionupdate', (event) {
      _compositionLength = (event as web.CompositionEvent).data.length;
    });
    listen('compositionend', (_) {
      _compositionStart = null;
      _readEditor();
    });
    listen('input', (_) => _readEditor());
    listen('selectionchange', (_) => _readEditor());
    _resize = web.ResizeObserver(
      ((JSArray<web.ResizeObserverEntry> entries, web.ResizeObserver _) {
        final height = entries.toDart.first.contentRect.height;
        if (mounted && height > 0 && height != _height) {
          setState(() => _height = height);
        }
      }).toJS,
    )..observe(editor);
    if (_focus.hasFocus) editor.focus();
  }

  void _readEditor() {
    final editor = _editor!;
    final text = editor.value;
    final start = _compositionStart;
    final backward = editor.selectionDirection == 'backward';
    final wasEmpty = _controller.text.isEmpty;
    _readingBrowser = true;
    try {
      _controller.value = TextEditingValue(
        text: text,
        selection: TextSelection(
          baseOffset: backward ? editor.selectionEnd : editor.selectionStart,
          extentOffset: backward ? editor.selectionStart : editor.selectionEnd,
        ),
        composing: start != null && start + _compositionLength <= text.length
            ? TextRange(start: start, end: start + _compositionLength)
            : TextRange.empty,
      );
    } finally {
      _readingBrowser = false;
    }
    if (wasEmpty != text.isEmpty && mounted) setState(() {});
  }

  void _applyExternalEdit() {
    final editor = _editor;
    if (_readingBrowser || editor == null) return;
    final value = _controller.value;
    if (editor.value != value.text) {
      _compositionStart = null;
      editor.value = value.text;
    }
    final selection = value.selection;
    if (selection.isValid && _focus.hasFocus) {
      editor.setSelectionRange(
        selection.start,
        selection.end,
        selection.baseOffset > selection.extentOffset ? 'backward' : 'forward',
      );
    }
    setState(() {});
  }

  void _styleEditor() {
    final editor = _editor;
    if (editor == null) return;
    final font = Theme.of(context).textTheme.bodyLarge!;
    final size = MediaQuery.textScalerOf(context).scale(font.fontSize!);
    final lineHeight = size * (font.height ?? 1.5);
    final rgb = font.color!
        .toARGB32()
        .toRadixString(16)
        .padLeft(8, '0')
        .substring(2);
    editor.disabled =
        !(widget.field.enabled ?? true) ||
        !(ModalRoute.isCurrentOf(context) ?? true);
    editor.style
      ..fontSize = '${size}px'
      ..lineHeight = '${lineHeight}px'
      ..minHeight = '${lineHeight}px'
      ..maxHeight = '${lineHeight * widget.field.maxLines!}px'
      ..color = '#$rgb';
    editor.style.pointerEvents = editor.disabled ? 'none' : 'auto';
  }

  @override
  Widget build(BuildContext context) {
    _styleEditor();
    final enabled = widget.field.enabled ?? true;
    return Focus(
      focusNode: _focus,
      canRequestFocus: enabled,
      includeSemantics: false,
      descendantsAreFocusable: false,
      onFocusChange: (focused) {
        if (focused) {
          _editor?.focus();
        } else {
          _editor?.blur();
        }
        if (mounted) setState(() {});
      },
      onKeyEvent: (node, event) {
        if (event.logicalKey != LogicalKeyboardKey.tab) {
          return KeyEventResult.skipRemainingHandlers;
        }
        if (event is KeyDownEvent) {
          if (HardwareKeyboard.instance.isShiftPressed) {
            node.previousFocus();
          } else {
            node.nextFocus();
          }
        }
        return KeyEventResult.handled;
      },
      child: Semantics(
        hitTestBehavior: SemanticsHitTestBehavior.transparent,
        child: GestureDetector(
          excludeFromSemantics: true,
          onTap: enabled ? _focus.requestFocus : null,
          child: InputDecorator(
            isFocused: _focus.hasFocus,
            isEmpty: _controller.text.isEmpty,
            decoration: InputDecoration(
              enabled: enabled,
              border: widget.field.decoration!.border,
              // The textarea supplies its own accessible name. A second
              // Flutter label would intercept pointer hits in semantics mode.
              label: ExcludeSemantics(
                child: Text(widget.field.decoration!.labelText!),
              ),
              hint: ExcludeSemantics(
                child: Text(widget.field.decoration!.hintText ?? ''),
              ),
            ),
            child: SizedBox(
              height: _height,
              child: HtmlElementView.fromTagName(
                tagName: 'textarea',
                onElementCreated: _create,
              ),
            ),
          ),
        ),
      ),
    );
  }

  @override
  void dispose() {
    _events.abort();
    _resize?.disconnect();
    _controller.removeListener(_applyExternalEdit);
    _focus.dispose();
    super.dispose();
  }
}
