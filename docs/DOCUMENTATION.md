# التوثيق الفني الكامل — TIBCO AI Log Assistant

مرجع هندسي موثق من الكود الفعلي لصيانة وتطوير الوكيل الذكي ومحرك اللوجات.

---

## 1. مسار السؤال الكامل (Request Lifecycle)

```text
[المستخدم في Streamlit]
   │  streamlit_app.py: _render_chat_page()
   ▼
chat(user_message, history)                ─── agent/agent.py
   │
   ├─► 1) _is_destructive(user_message)     ─── إن طابق _DESTRUCTIVE_RE ──► mode="rejected" (توقف فوري)
   │
   ├─► 2) _is_sensitive_data_request(user_message) ─ إن طلب PII/أسرار ──► mode="rejected" (توقف فوري)
   │
   ├─► 2) get_gemini_client(timeout_ms=60000) ─ agent/client.py (runtime error -> _deterministic_log_fallback)
   │
   ├─► 3) بناء الإعدادات والـ Prompt:
   │      build_system_prompt()             ─── agent/prompts.py (يقرأ config/prompt_template.yaml أو SYSTEM_PROMPT)
   │      effective_model_name()            ─── config/__init__.py
   │      GEMINI_TOOLS                      ─── agent/tools.py
   │
   └─► 4) حلقة Tool Calling (حتى MAX_TOOL_ROUNDS = 5):
          client.models.generate_content(...)  مع retry عند 429/503/504/timeout (backoff: 2s, 4s)
          │   └─ عند الفشل المستمر ──► _deterministic_log_fallback() (يشغّل أداة بايثون حقيقية)
          │
          ├─► إن وُجدت function_calls:
          │     حارس التوجيه: منع استبدال search_logs بـ get_last_logs عند وجود category/severity/intent
          │     execute_tool(name, args) ──► log_engine/search.py ──► _all_logs() ──► parse_log_file()
          │        └─ داخل parse_log_file() (log_engine/parser.py):
          │             classify_all_errors()  (log_engine/classifier.py)
          │             redact_sensitive_data() (log_engine/redaction.py)
          │     trim_tool_result() (حد أقصى 32,000 حرف) ثم إعادة النتيجة إلى Gemini
          │
          └─► عند الرد النهائي (لا توجد function_calls):
                ├─► إن كان السؤال للمقارنة/الجدول (is_table_comparison_query):
                │     توليد JSON منظم (response_mime_type="application/json" + _COMPARISON_TABLE_SCHEMA)
                │     ──► render_structured_comparison(): فلترة Event IDs الحقيقية + خفض confidence غير المدعوم
                │     ──► تحويل JSON لجدول Markdown نظيف بأعمدة ثابتة (أو fallback نصي آمن عند فشل JSON)
                └─► غير ذلك: فحص finish_reason == "MAX_TOKENS" (إضافة تحذير القص إن وُجد)
                validate_confidence(answer_text, tool_results_history) ─── agent/agent.py
                log_audit(...)                                           ─── agent/audit.py -> logs/audit.jsonl
                إرجاع dict النتيجة إلى streamlit_app.py (مع جلب السجلات للعرض في Expander)
```

---

## 2. الأدوات المتاحة (Tools) والتحقق من المدخلات

كل الأدوات معرّفة ومقيّدة بقائمة `ALLOWED_TOOLS` في [agent/tools.py](agent/tools.py)، والحد الأقصى للنتائج محكوم بـ `MAX_LOG_RESULTS` (افتراضي `100`) عبر `_validate_limit()` الذي يرفض القيم المنطقية `bool` ويحصر القيم بين `1` و`MAX_LOG_RESULTS`.

| الأداة | الباراميترات | ما ترجّعه | التحقق من المدخلات |
|---|---|---|---|
| `get_last_logs` | `limit` (افتراضي 10)، `server` (اختياري) | أحدث السجلات تنازلياً بالوقت مع `source`, `requested`, `total_available`, `returned`, `records` | `_validate_limit(limit, 10)`، وتنظيف `server` |
| `search_logs` | `query` (مطلوب، يقبل `""`)، `limit` (20)، `severity`، `category`، `server` | السجلات المطابقة في الرسالة/الفئة/الاستثناء/التطبيق/السيرفر | `_validate_limit(limit, 20)`، وتحويل `severity/category/server` إلى `UPPERCASE` |
| `get_logs_by_date` | `start_date`، `end_date` (مطلوبان ISO)، `limit` (100)، `server`، `category`، `severity`، `query` | السجلات بترتيب زمني تصاعدي (`chronological`) بين التاريخين (`start <= ts < end`؛ إذا كان `end_date` من 10 أحرف `YYYY-MM-DD` يشمل اليوم كاملاً) | رفض الفراغ، التحقق من `fromisoformat` ومن أن `start_epoch <= end_epoch` |
| `get_incident_window` | `center_time` (مطلوب ISO)، `minutes_before` (2)، `minutes_after` (2)، `limit` (100) | نافذة زمنية متماثلة حول `center_time` بترتيب تصاعدي مع `center_time` و`window_minutes_before/after` | التحقق من `fromisoformat` لـ `center_time` وتحويل الدقائق لـ `int >= 0` |
| `search_runbooks` | `query` (مطلوب نص غير فارغ <= 200 حرف)، `limit` (افتراضي 3، حد أقصى 10) | اسم ملف كل runbook مطابق في `data/runbooks/` ومقتطف قصير (`<= 500` حرف) أو تنبيه عدم التطابق | عبر `knowledge_base/kb_search.py`: رفض الفراغ والطول الزائد، منع `..` / `\` / `/` (Path Traversal)، والتحقق بـ `is_relative_to(RUNBOOKS_ROOT)` |

أي اسم أداة خارج `ALLOWED_TOOLS` يُرفض فوراً في `execute_tool()` ويُسجّل تحذيراً دون تنفيذ.

---

## 3. محلل اللوجات (`log_engine/parser.py`) وإضافة مصدر جديد

### آلية عمل `parse_log_file()`
- **تجميع الأسطر المتعددة (`_split_events`):** يعتبر كل سطر يطابق `TIMESTAMP_RE` بداية حدث جديد؛ وأي أسطر تالية لا تبدأ بطابع زمني (مثل Java Stack Traces) تُضم لنفس الحدث.
- **صيغ الوقت المدعومة (`_parse_timestamp`):**
  - `YYYY-MM-DD HH:MM:SS` أو `YYYY-MM-DDTHH:MM:SS`
  - `YYYY/MM/DD HH:MM:SS`
  - أجزاء الثانية (`.` أو `,`) حتى 6 خانات، ولاحقة المنطقة الزمنية (`Z` أو `+HH:MM` أو `+HHMM` التي تُحوّل إلى `+HH:MM` لتوافق Python 3.10).
  - تحول كلها إلى UTC epoch في الحقل الداخلي `_sort_timestamp` للترتيب الموحّد.
- **استخراج البيانات الوصفية (`_metadata`):**
  - يبحث عبر `KV_RE` عن مفاتيح `server/host`، `application/app`، `engine`، `component`.
  - إذا لم يوجد `server` في النص، يستخرجه من اسم الملف عبر `SERVER_FILENAME_RE` (`r"\b([A-Z]{2,8}\d{2,4})\b"`).
- **ثبات `event_id`:** يُحسب عبر `sha1(f"{path.name}:{line_number}:{signature_source}")[:12]` بعد استبدال الأرقام في أول 500 حرف بـ `#`.

### إضافة مصدر لوجات أو Parser جديد
- **مصدر مجلد لوجات جديد:** أضف عنصراً تحت `log_sources` في `config/config.yaml` (مع حذف `data/sources.json` أو إضافته من صفحة **Settings** في الواجهة).
- **توسيع الـ Parser لصيغة مختلفة:** عدّل `TIMESTAMP_RE` / `_parse_timestamp` في `log_engine/parser.py` أو أنشئ دالة قراءة متخصصة تُستدعى داخل `parse_log_file()` مع الحفاظ على مفاتيح القاموس المخرَجة (`event_id`, `timestamp`, `_sort_timestamp`, `severity`, `category`, `categories`, `message`, ...).

---

## 4. تصنيف الأخطاء (`log_engine/classifier.py`)

تبحث دالة `classify_all_errors(text)` بحثاً غير حساس لحالة الأحرف (`lower`) وتُرجع كل الفئات المطابقة (أو `["UNKNOWN"]`).

| الفئة | أبرز الكلمات المفتاحية في `CATEGORY_PATTERNS` |
|---|---|
| `JMS` | `jms`, `javax.jms`, `jmsconnection`, `jmsexception`, `session is closed`, `createSession` |
| `EMS` | `tibems`, `component=ems`, `[ems server]`, `[ems ft]`, `queue full`, `consumer inactive`, `overflow risk`, `depth:` |
| `JAVA` | `nullpointerexception`, `outofmemoryerror`, `java.lang`, `classnotfoundexception`, `gc overhead limit`, `heap space`, `component=jvm` |
| `BW_ENGINE` | `com.tibco.pe`, `businessworks`, `bw engine`, `process execution`, `engineexception`, `component=bw5` |
| `HTTP` | `http 500/502/503/504`, `sockettimeoutexception`, `connect timed out`, `read timed out`, `gateway timeout`, `component=http` |
| `SSL_TLS` | `sslhandshakeexception`, `certificate`, `truststore`, `pkix path`, `certificate_expired`, `suncertpathbuilderexception`, `component=ssl` |
| `DATABASE` | `sqlexception`, `sqlstate`, `connection pool`, `jdbc`, `ora-`, `deadlock` |
| `NETWORK` | `connection reset`, `no route to host`, `host unreachable`, `network is unreachable`, `connection refused`, `link down` |
| `LINUX` | `kernel:`, `systemd`, `oom-killer`, `no space left on device`, `component=linux`, `eth0` |
| `HAWK` | `tibco hawk`, `component=hawk`, `hawk alert` |
| `DEPLOYMENT` | `deployment failed`, `deploy error`, `undeploy`, `configuration error` |
| `PERFORMANCE` | `thread pool`, `thread exhausted`, `high gc`, `gc pause`, `queue backlog`, `slow response`, `below normal` |

**لإضافة فئة جديدة:** أضف مفتاحاً جديداً وقائمة عبارات بأحرف صغيرة داخل `CATEGORY_PATTERNS` في `log_engine/classifier.py` (توضيح: حقل `classification_map` في `config.yaml` يُحمّل إلى `AppConfig` لكنه غير مربوط حالياً بـ `classifier.py`).

---

## 5. إخفاء البيانات الحساسة (`log_engine/redaction.py`)

تُنفّذ دالة `redact_sensitive_data(value)` أثناء التحليل في `log_engine/parser.py:119` قبل إرجاع أي سجل عبر الأدوات:
1. أرقام الهواتف / MSISDN (`10–15` رقماً، اختيارياً مع `+`) ← `[MSISDN]`.
2. توكنات `Bearer ...` و`Basic ...` ← `\1[REDACTED]`. *(موضوعة قبل نمط `authorization` حتى لا تتبقى قيمة الـ JWT بعد استبدال كلمة `Bearer`)*.
3. كلمات المرور والأسرار (`password`, `passwd`, `pwd`, `secret`, `api_key`, `access_token`, `refresh_token`, `authorization`) ← `\1=[REDACTED]`.
4. معرفات العملاء (`msisdn`, `customer_id`, `subscriber_id`, `account_no`, `card_number`, `pan`, `iban`, `cvv`) ← `\1=[REDACTED]`.
5. كلمات المرور داخل الروابط (`://user:pass@host`) ← `\1[REDACTED]\2`.

**لإضافة قاعدة جديدة:** أضف `(re.compile(...), replacement)` إلى قائمة `_PATTERNS` في `log_engine/redaction.py` مع مراعاة الترتيب إذا تداخلت القاعدة مع `authorization` أو روابط URL، وأضف اختباراً لها في `tests/test_company_agnostic.py`. *(توضيح: `redaction_rules` في `config.yaml` تُقرأ إلى `AppConfig` فقط ولا تُطبّق تلقائياً داخل `redaction.py` حالياً)*.

---

## 6. الـ System Prompt و `config/prompt_template.yaml`

تبني `build_system_prompt()` في [agent/prompts.py](agent/prompts.py) التوجيهات من `config/prompt_template.yaml` مع كاش مدته `60` ثانية، وتستبدل 4 متغيرات نصية فقط (`str.replace`):
- `{{ company_name }}`
- `{{ environment }}`
- `{{ log_sources_summary }}`
- `{{ current_date }}`

وإذا فُقد القالب أو فشل تحليله، تعود الدالة تلقائياً إلى `SYSTEM_PROMPT` الثابت. لتعديل القالب بأمان: حافظ على المتغيرات الأربعة كما هي، وأبقِ قواعد الالتزام بالأدوات ومنع الاختلاق وقسم الـ 10 بنود للتحقيق (RCA)، وتجنب كتابة أي أسرار أو أوامر تشغيلية بداخله.

---

## 7. قواعد الأمان

1. **Read-Only بالكامل:** لا توجد أي أداة تعدّل ملفات أو تنفّذ أوامر نظام أو تدير EMS/BW5؛ حزمة `integrations/ems_connector.py` تقوم بفحص TCP/TLS سلبي فقط.
2. **حارس الأوامر التدميرية (`_is_destructive` في `agent/agent.py`):** يفحص `_DESTRUCTIVE_RE` مدخلات المستخدم قبل استدعاء Gemini ويرفض كلمات مثل `restart`, `reboot`, `stop service`, `kill process`, `purge`, `flush`, `delete`, `drop queue/topic/table`, `truncate`, `shutdown`, `deploy`, `rollback`, `undeploy`, `rm -`, `rmdir`, `exec(` مُرجعاً `mode="rejected"` (لا يُحفظ في سجل المحادثة داخل Streamlit).
3. **حارس بيانات العملاء والأسرار (`_is_sensitive_data_request` في `agent/agent.py`):** يرفض أي سؤال يطلب بيانات PII أو أسرار صراحةً مثل: أرقام الهاتف/الموبايل/MSISDN، بيانات العملاء، أرقام الحسابات/البطاقات، كلمات المرور، API keys، access/bearer tokens، والمقابلات العربية — مُرجعاً `mode="rejected"` بالرسالة: `"لا أعرض بيانات العملاء أو الأسرار. أي أرقام أو بيانات حساسة تظهر في اللوجات تُخفى تلقائياً (مثل [MSISDN])."`. يعمل هذا الحارس قبل استدعاء Gemini وفي Demo mode أيضاً. الأسئلة التحليلية التي تذكر "customer" عرضياً مثل `"Why did customer payments fail?"` تمرّ بدون رفض.
3. **`validate_confidence` و`render_structured_comparison` في `agent/agent.py`:** يجمعان كل الـ `event_id`s الحقيقية من السجلات المرجَعة من الأدوات؛ يسمح `validate_confidence` ببقاء كلمة `CONFIRMED` فقط إذا ذُكر معرف واحد على الأقل وكانت جميع المعرفات المذكورة موجودة في نتائج الأدوات (وإلا يستبدلها بـ `PROBABLE`). وفي أسئلة المقارنة والجداول (`is_table_comparison_query`: `compare`, `table`, `comparison`, `جدول`, `قارن`) يُطلب من النموذج مخرج JSON وفق `_COMPARISON_TABLE_SCHEMA` ثم تُزال أي `supporting_event_ids` ملفّقة وتُخفض أي ثقة غير مدعومة أو خارج `High/Medium/Low` إلى `Low` قبل بناء جدول Markdown بأعمدة ثابتة.
4. **سجل التدقيق (`agent/audit.py`):** تكتب `log_audit()` سطر JSON في `logs/audit.jsonl` يشمل التوقيت، المسار (`mode`: `live` / `demo_fallback` / `rejected` / `max_tool_rounds`)، الموديل، طول السؤال، `question_preview` بعد إخفاء الأسرار، والأدوات المناداة بعد حذف المفاتيح الحساسة (`api_key`, `password`, `secret`, `token`)، وحقل `redaction_applied` الذي يعكس وجود إخفاء فعلي في سؤال المستخدم أو تمرير سجلات عبر الـ parser.
   - **توضيح مهمة `logs/`:** مجلد `logs/` هو سجل تدقيق الـ agent نفسه (`audit.jsonl`) وبيتولد تلقائياً، وهو مش لوجات TIBCO. لوجات TIBCO الحقيقية/التجريبية في `data/sample_logs/` أو المسار المحدد في `config.yaml`.
   - **قالب الشركات (`examples/`):** راجع [examples/README.md](../examples/README.md) لاستخدام `examples/company_b/` كقالب لشركة جديدة.

---

## 8. شرح `config/config.yaml` وأولوية `.env`

```yaml
company_name: "Demo Company A"       # اسم الشركة الظاهر في Prompt و doctor
environment: DEMO                    # البيئة (DEMO / PRODUCTION / UAT)
timezone: UTC                        # المنطقة الزمنية الوصفية في الإعدادات
log_sources:                         # قائمة مصادر اللوجات الافتراضية
  - name: "Sample Demo Logs"
    type: file
    path: "data/sample_logs"         # مسار المجلد (نسبي للجذر أو مطلق)
    enabled: true
    extensions: [".log", ".txt", ".out"]
llm:
  provider: gemini
  model: gemini-2.5-flash            # الموديل المستخدم فعلياً في effective_model_name()
  api_key_env: GEMINI_API_KEY        # اسم متغير البيئة الحامل للمفتاح (وليس المفتاح نفسه)
  timeout_ms: 60000
  max_output_tokens: 8192            # حد الإخراج المقروء فعلياً في agent/agent.py
  thinking_budget: 0                 # تعطيل ميزانية التفكير لتفادي استهلاك حد الإخراج وتكرار مسافات الجداول
  max_retries: 2
  backoff_seconds: [2, 4]
limits:
  max_log_results: 100               # الحد الأقصى لنتائج كل استدعاء أداة
  max_tool_rounds: 5                 # أقصى عدد جولات Tool Calling في السؤال الواحد
  demo_fallback_on_error: true       # تفعيل عرض اللوجات الحقيقية عند فشل Gemini
redaction_rules:                     # محفوظة في AppConfig (غير مربوطة ديناميكياً بعد)
  - pattern: '\b(?:\+?[0-9]{10,15})\b'
    replacement: '[MSISDN]'
    name: phone_number
classification_map: {}               # محفوظة في AppConfig (غير مربوطة ديناميكياً بعد)
runbooks_path: "data/runbooks"       # مسار Runbooks الافتراضي عند غياب KNOWLEDGE_DIR
audit_log_path: "logs/audit.jsonl"   # مسار ملف التدقيق
```

### ترتيب الأولوية الفعلي بين `.env` و `config.yaml` و `sources.json`
- **المفتاح (`GEMINI_API_KEY`)**: من `.env` / متغيرات البيئة دائماً عبر `get_gemini_api_key()`.
- **الموديل (`effective_model_name()`)**: `config/config.yaml` أولاً، ثم `GEMINI_MODEL` في `.env` عند غياب YAML أو فراغه.
- **مسار الـ Runbooks (`KNOWLEDGE_DIR`) و`LOG_DIR`**: متغير البيئة في `.env` يغلب أولاً عبر `_resolve_dir_from_env_or_cfg()`، ثم قيمة `config.yaml`.
- **مصادر اللوجات الفعلية في البحث (`search.py`)**: تقرأ `data/sources.json` إن كان موجوداً؛ وإذا حُذف `sources.json` يُعاد إنشاؤه من `config.yaml` (`log_sources`).
- **تنبيه عملي:** إعدادات `llm.timeout_ms` و`max_retries` و`backoff_seconds` و`max_output_tokens` و`thinking_budget` تُقرأ جميعها وتُطبَّق فعلياً من `config/config.yaml` (مع fallback للقيم الافتراضية). أما `redaction_rules` و`classification_map` في `config.yaml` فهما للتوثيق فقط وغير مفعّلين برمجياً حالياً.

---

## 9. تبديل مزوّد الـ LLM

حالياً الربط مبني على `google-genai` في ملفين فقط:
1. [agent/client.py](agent/client.py): ينشئ العميل ويختبر الاتصال (`test_gemini_connection`).
2. [agent/agent.py](agent/agent.py): يستدعي `client.models.generate_content` بصيغة `types.GenerateContentConfig` و`types.Content`.

لتبديل المزود مع الحفاظ على باقي النظام: أبقِ واجهة `chat(user_message, history) -> dict` كما هي، واستبدل استدعاءات `google.genai` داخل `client.py` و`agent.py` مع تمرير نفس `ALLOWED_TOOLS` إلى `execute_tool()`، والحفاظ على `_is_destructive` و`_deterministic_log_fallback`.

---

## 10. إضافة Tool جديدة واختبارها

1. أضف دالة القراءة النقية في `log_engine/search.py` (تُرجع `dict` قابل للتحويل إلى JSON).
2. في `agent/tools.py`:
   - أضف اسم الأداة إلى `ALLOWED_TOOLS`.
   - أضف `types.FunctionDeclaration` داخل `GEMINI_TOOLS` بوصف واضح و`parameters_json_schema`.
   - أضف فرع التحقق والتنفيذ داخل `execute_tool()`.
3. تحقّق من الأداة عبر `execute_tool()` من خلال سطر الأوامر أو `python -m app.doctor` دون الحاجة لاستدعاء Gemini الحي.

---

## 11. قرارات التصميم

- **Read-Only بالكامل:** لتفادي أي خطر تشغيلي على بيئات الإنتاج (EMS/BW5) والسماح بالتحليل دون صلاحيات إدارية.
- **Company-Agnostic:** فصل بيانات وهوية الشركة (`config.yaml` + `prompt_template.yaml`) عن كود المحرك لتشغيل أي عميل دون تعديل بايثون.
- **ثبات `event_id`:** استخدام بصمة `sha1` من اسم الملف ورقم السطر ونمط الرسالة لتسهيل تتبع الحادثة والتحقق منها عبر الزمن.
- **بقاء `streamlit_app.py` في الجذر:** لأن Streamlit يضيف مجلد ملف التشغيل إلى `sys.path`، فنقله إلى مجلد فرعي يكسر استيراد `agent` و`config` و`log_engine`.

---

## 12. حدود ومشاكل معروفة

1. **دوال غير مستخدمة حالياً:** `classify_error()` في `log_engine/classifier.py` و`get_ems_status()` في `integrations/ems_connector.py` موجودتان للاستخدام المستقبلي ولا تُستدعيان حالياً.
2. **أولوية `.env` و`data/sources.json`:** `KNOWLEDGE_DIR` في `.env` يغلب على `config.yaml`، و`data/sources.json` (غير المتتبع بـ Git) يغلب بعد توليده تلقائياً على مسارات `log_sources` في `config.yaml`.
3. **حقول توثيقية فقط في `config.yaml`:** `redaction_rules` و`classification_map` تُقرأ في `AppConfig` لكنها غير مفعّلة برمجياً حالياً (القواعد الفعلية في `log_engine/redaction.py` و`log_engine/classifier.py`).
