# Проверка локальной архитектуры 0.3

Проверено на Linux x86_64, CPython 3.12. Реального Supabase-проекта, аккаунтов мессенджеров, Ollama/llama.cpp моделей, whisper.cpp модели или GPU в проверке не было. Внешние сервисы не эксплуатировались.

Выполнены:

- Unit/ASGI проверки: local mode блокирует cloud/sync/remote DB; Ollama/llama.cpp protocol и Pydantic validation; cloud consent/revoke/policy; local vectors и lexical fallback; HTML escaping/viewer; Fernet originals; SQLCipher reopen/wrong-key rejection.
- Настоящий Tesseract OCR синтетического PNG с текстом (без provider mock).
- Device → canonical server API на отдельных SQLite-файлах: task/document sync, original download на втором устройстве, account mismatch, duplicate operation, stale version, conflict resolution, tombstone и правка во время upload. Передача учебных наборов временно отключена; входящие наборы от несовместимого сервера отклоняются.
- Одноразовый PostgreSQL/pgvector: обе миграции, ownership/RLS, cross-tenant FK, vector retrieval; sync CAS/receipt и запрет прямого чтения sync tables authenticated-ролью.
- Настоящий loopback HTTP desktop runtime: planner → task → upload → отдельный parser subprocess → encrypted original → download/viewer. Из исходников и из PyInstaller Linux executable, включая SQLCipher mode.
- Ruff lint/format и `git diff --check`. OpenAPI обновлён.
- Повторная version-specific PyPI inventory для server/desktop/encryption dependencies. Во время работы advisory для промежуточного pypdf 6.21.0 потребовала перехода на 6.21.2; промежуточная версия не является финальным pin.

Воспроизведение:

```sh
pip install -r requirements.txt -r requirements-dev.txt -r requirements-desktop.txt -r requirements-local-encryption.txt
python -m unittest discover -s tests -v
python tools/desktop_smoke.py --database-cipher sqlcipher
pyinstaller --clean desktop/knowly.spec
python tools/desktop_smoke.py --binary dist/knowly/knowly --database-cipher sqlcipher
```

Для pgvector нужен отдельный disposable PostgreSQL; инструкции и защита переменными описаны в README. CI запускает отдельный pgvector service. Windows/macOS manual build workflow подготовлен, но здесь не выполнялся.

Не проверены качество ответов настоящих локальных моделей, скорость/VRAM/CPU на целевых компьютерах, native GUI/fullscreen в ОС, whisper.cpp/eSpeak NG вывод, production Supabase Auth/Storage/инфраструктура, аппаратное ускорение и длительные offline/reconnect нагрузки. Требуется отдельная проверка frontend integration, подписей/обновлений и региональных/детских правовых требований до публичного релиза.
