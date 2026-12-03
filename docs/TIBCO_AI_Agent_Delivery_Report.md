# تقرير تسليم — TIBCO AI Log Assistant
**تاريخ التسليم:** 28 نوفمبر 2026  
**الإصدار:** PoC v0.1  
**المسار:** `d:\tibco_ai_agent_mvp\tibco_ai_agent_mvp`

---

## 1. ملخص تنفيذي

نظام ذكاء اصطناعي **قراءة فقط (Read-Only)** لتحليل لوجات TIBCO BW5 / EMS / Hawk / Linux بالعربي والإنجليزي، مبني على:
- **Google Gemini API** (Function Calling) عبر `google-genai` SDK
- **Streamlit** كواجهة ويب تفاعلية
- **Python 3.10+** مع بنية وحدات نظيفة

النظام يحلل اللوجات المحلية **بدون أي صلاحيات تعديل أو تنفيذ** على السيرفرات.  
عند انقطاع Gemini (429/503/504)، يتحول تلقائياً لـ **Demo Fallback** ويُظهر اللوجات الحقيقية بأدوات Python بدون هلوسة.

> [!IMPORTANT]
> يتطلب التشغيل الحي ضبط `GEMINI_API_KEY` صالح من Google AI Studio (`https://aistudio.google.com/apikey`) داخل ملف `.env`.

---

## 2. هيكل الملفات الكامل

```text
tibco_ai_agent_mvp/
│
├── streamlit_app.py          # الواجهة الرئيسية (Chat + Live Logs + Settings)
├── run_ui.ps1                # تشغيل Streamlit على Windows (127.0.0.1:8505)
├── run_ui.sh                 # تشغيل Streamlit على Linux (127.0.0.1:8505)
├── requirements.txt          # اعتمادات Python بإصدارات مثبتة
├── .env                      # GEMINI_API_KEY وإعدادات البيئة (خارج Git)
├── .env.example              # قالب .env للتوزيع
├── .gitignore                # يستثني .env, logs/, .venv/, data/sources.json
│
├── agent/                    # قلب النظام — حلقة الـ Agent
│   ├── agent.py              # chat() + الحارسان + validate_confidence + fallback
│   ├── audit.py              # تسجيل كل turn في logs/audit.jsonl
│   ├── client.py             # get_gemini_client() — يقرأ الـ key في كل استدعاء
│   ├── prompts.py            # build_system_prompt() من prompt_template.yaml
│   └── tools.py              # GEMINI_TOOLS + execute_tool() + trim_tool_result()
│
├── config/
│   ├── config.yaml           # الإعدادات الرئيسية (شركة، LLM، مسارات)
│   ├── prompt_template.yaml  # قالب System Prompt القابل للتعديل
│   └── __init__.py           # AppConfig (Pydantic) + get_app_config() + الثوابت
│
├── log_engine/               # محرك تحليل اللوجات
│   ├── parser.py             # تحليل الملفات (multiline، timestamps، redaction)
│   ├── search.py             # get_last_logs، search_logs، get_logs_by_date، get_incident_window
│   ├── redaction.py          # إخفاء MSISDN، passwords، tokens، credentials
│   └── classifier.py         # تصنيف الأخطاء (مستخدم من parser عبر classify_all_errors)
│
├── integrations/
│   ├── sources.py            # إدارة مصادر اللوجات (data/sources.json)
│   └── ems_connector.py      # فحص TCP/TLS سلبي لـ EMS (لا تعديل)
│
├── knowledge_base/
│   └── kb_search.py          # search_runbooks() — بحث في data/runbooks/
│
├── data/
│   ├── sample_logs/          # لوجات تجريبية (MTB01, REC01)
│   ├── runbooks/             # وثائق التشغيل (Markdown)
│   └── sources.json          # قائمة المصادر النشطة (تُنشأ تلقائياً، خارج Git)
│
├── examples/
│   ├── README.md             # شرح الغرض من المجلد
│   └── company_b/            # قالب لشركة بصيغة لوجات مختلفة
│
├── app/
│   └── doctor.py             # فحص صحة النظام (python -m app.doctor)
│
├── docs/
│   ├── DOCUMENTATION.md      # مرجع هندسي كامل
│   ├── TIBCO_AI_Agent_Delivery_Report.md
│   └── TIBCO_AI_Agent_Delivery_Report.docx
│
└── logs/                     # سجل تدقيق الـ Agent (يُنشأ تلقائياً، خارج Git)
    └── audit.jsonl
```

---

## 3. مسار السؤال الكامل (Request Flow)

```
المستخدم يكتب سؤال
        │
        ▼
chat(user_message, history)                    ← agent/agent.py
        │
        ├─► 1) _is_destructive(msg)?           ← يرفض restart/delete/purge/...
        │       └─► mode="rejected" ───────────────────────────────────────► audit
        │
        ├─► 2) _is_sensitive_data_request(msg)? ← يرفض طلبات PII/أسرار
        │       └─► mode="rejected" ───────────────────────────────────────► audit
        │
        ├─► 3) get_gemini_client()             ← agent/client.py
        │       └─► RuntimeError? ─► _deterministic_log_fallback()
        │                               └─► mode="demo_fallback" ──────────► audit
        │
        ├─► 4) build_system_prompt()           ← agent/prompts.py
        │       └─► prompt_template.yaml + config.yaml
        │
        └─► 5) حلقة Tool Calling (MAX_TOOL_ROUNDS = 5)
                │
                ├─► Gemini generate_content() [retry: 429/503/504]
                │
                ├─► function_calls → execute_tool()  ← agent/tools.py
                │       ├─ get_last_logs()      ← log_engine/search.py
                │       ├─ search_logs()
                │       ├─ get_logs_by_date()
                │       ├─ get_incident_window()
                │       └─ search_runbooks()    ← knowledge_base/kb_search.py
                │
                ├─► validate_confidence()       ← يتحقق من Event IDs
                │
                ├─► render_structured_comparison() ← للجداول المقارنة (JSON Schema)
                │
                └─► mode="live" ─────────────────────────────────────────► audit
```

---

## 4. الحارسان الأمنيان

### 4.1 حارس الأوامر التدميرية (`_is_destructive`)
يرفض كل أمر يطلب تعديل النظام:

| الكلمات المرفوضة |
|---|
| restart, reboot, stop service, start service, kill process |
| purge, flush, delete, drop queue/topic/table/database |
| truncate, shutdown, deploy, rollback, undeploy |
| rm -, rmdir, format disk, exec( |

**الرد:** `⛔ Request rejected. This system is read-only.`

### 4.2 حارس بيانات العملاء والأسرار (`_is_sensitive_data_request`)
يرفض أي طلب صريح لبيانات PII أو أسرار:

| English | عربي |
|---|---|
| phone numbers, mobile numbers, MSISDN | أرقام الموبايل/الجوال/الهاتف/العملاء |
| customer data/ids/info/records/list | بيانات/معلومات/تفاصيل العملاء |
| account/card numbers, passwords | كلمة السر/المرور، باسوورد |
| API keys, access/bearer/auth tokens | أسرار، مفاتيح API/السر/الخاصة |

**الرد:** `لا أعرض بيانات العملاء أو الأسرار. أي أرقام أو بيانات حساسة تظهر في اللوجات تُخفى تلقائياً (مثل [MSISDN]).`

**استثناء ذكي:** الأسئلة التحليلية التي تبدأ بـ Why/How/When/What أو "Show me the last..." لا تُرفض حتى لو ذكرت customer عرضياً.

### 4.3 Redaction التلقائي (`log_engine/redaction.py`)
يُطبَّق على كل سجل لوج قبل إرساله لـ Gemini:

| النمط | ما يُخفى |
|---|---|
| أرقام 10–15 رقم | `[MSISDN]` |
| Bearer/Basic tokens | `Bearer [REDACTED]` |
| password=/secret=/api_key= | `password=[REDACTED]` |
| msisdn=/account_no=/card_number= | `msisdn=[REDACTED]` |
| Credentials في URLs | `://user:[REDACTED]@host` |

---

## 5. الأدوات الخمس (Tools)

| الأداة | الغرض | المعاملات الرئيسية |
|---|---|---|
| `get_last_logs` | آخر N سجل بدون فلتر | `limit`, `server` |
| `search_logs` | بحث بكلمة/شدة/فئة | `query`, `limit`, `severity`, `category`, `server` |
| `get_logs_by_date` | نطاق زمني بالتاريخ ISO | `start_date`, `end_date`, `limit` |
| `get_incident_window` | نافذة ±دقائق حول حدث | `center_time`, `minutes_before`, `minutes_after` |
| `search_runbooks` | بحث في وثائق التشغيل | `query` |

كل أداة تُرفض إذا مررت معاملات من نوع خاطئ (validation guard في `tools.py`).

---

## 6. الإعدادات الرئيسية

### `config/config.yaml`
```yaml
company_name: "Demo Company A"
environment: "DEMO"
llm:
  provider: "gemini"
  model: "gemini-2.5-flash"      # يُقرأ من هنا أولاً (يغلب .env)
  api_key_env: "GEMINI_API_KEY"  # اسم متغير البيئة (ليس القيمة)
  max_output_tokens: 8192        # أقصى طول للرد
  thinking_budget: 512           # ميزانية التفكير للموديل
  timeout_ms: 60000
  max_retries: 3
  backoff_seconds: [2, 4]
```

### أولوية الإعدادات
```
.env  >  GEMINI_API_KEY (القيمة الفعلية)
config.yaml  >  llm.model (اسم الموديل يُقرأ من هنا)
```

> [!WARNING]
> `redaction_rules` و`classification_map` في `config.yaml` **للتوثيق فقط** — تعديلهما لا يؤثر على السلوك الحالي. الـ Redaction يعمل من `log_engine/redaction.py` مباشرة، والتصنيف يعمل من `log_engine/classifier.py` عبر `classify_all_errors()` المستدعاة في `parser.py`.

---

## 7. التنصيب والتشغيل

```powershell
# 1. إعداد البيئة (Windows)
cd d:\tibco_ai_agent_mvp\tibco_ai_agent_mvp
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

# 2. إعداد .env
copy .env.example .env
# ضع GEMINI_API_KEY الصحيح من Google AI Studio داخل .env

# 3. فحص صحة النظام
.\.venv\Scripts\python.exe -m app.doctor

# 4. تشغيل الواجهة
# Windows:
.\run_ui.ps1
# Linux:
chmod +x run_ui.sh && ./run_ui.sh
# تُفتح على: http://127.0.0.1:8505
```

---

## 8. ربط شركة جديدة (5 خطوات)

1. انسخ `examples/company_b/config_company_b.yaml` فوق `config/config.yaml`
2. عدّل `company_name`, `environment`, `log_sources.path`
3. احذف `data/sources.json` إن وُجد ثم شغّل `python -m app.doctor`
4. في الواجهة: **Settings** → تأكد من مسار اللوجات (`Test Connection`)
5. ابدأ الأسئلة — المحلل يدعم `YYYY-MM-DD` و `YYYY/MM/DD`، وصيغ مثل `2026 Nov 04 14:30:01` تحتاج تعديل `TIMESTAMP_RE` واختبار على عينة العميل

---

## 9. سجل التدقيق (`logs/audit.jsonl`)

كل سؤال يُسجَّل بـ:
```json
{
  "timestamp": "2026-11-28T04:00:00+00:00",
  "mode": "live|demo_fallback|rejected|max_tool_rounds",
  "model": "gemini-2.5-flash",
  "question_len": 42,
  "question_preview": "Show me the last 10...",
  "redaction_applied": true,
  "tools": [{"name": "get_last_logs", "args": {"limit": 10}}]
}
```

> [!NOTE]
> `logs/` هو سجل تدقيق الـ Agent فقط — **ليس** لوجات TIBCO. اللوجات الحقيقية في `data/sample_logs/` أو المسار المحدد في `config.yaml`.

---

## 10. المشاكل المكتشفة أثناء المراجعة وما تم إصلاحه

| # | المشكلة | الملف | الحالة |
|---|---|---|---|
| 1 | `redaction_applied=False` ثابتة في `log_audit` رغم أن الـ Redaction يعمل | `agent/agent.py` | ✅ تم إصلاحه |
| 2 | `max_output_tokens` ثابتة في الكود بدل قراءتها من `config.yaml` | `agent/agent.py` | ✅ تم إصلاحه |
| 3 | `llm.timeout_ms` و`max_retries` و`backoff_seconds` غير مطبقة من `config.yaml` | `agent/agent.py` | ✅ تم إصلاحه |
| 4 | `validate_confidence` لا تتحقق من Event IDs الفعلية | `agent/agent.py` | ✅ تم إصلاحه |
| 5 | `search_runbooks` غير متاحة كـ Tool في الـ Agent (Chat) | `agent/tools.py` | ✅ تم إضافتها |
| 6 | الجداول تتقطع عند الردود الطويلة | `agent/agent.py` | ✅ تم إصلاحه بـ JSON Schema |
| 7 | طلبات بيانات العملاء/أسرار لا تُرفض في Demo mode | `agent/agent.py` | ✅ تم إضافة `_is_sensitive_data_request` |
| 8 | سطر `logger =` بدون سطر فارغ قبله | `agent/agent.py` | ✅ تم تصحيحه |

---

## 11. حدود وملاحظات التسليم (من الكود الفعلي)

| البند | التفاصيل |
|---|---|
| `redaction_rules` في `config.yaml` غير مفعّلة | الـ Redaction يعمل من كود ثابت في `log_engine/redaction.py` (تعليق تحذيري موجود) |
| `classification_map` في `config.yaml` غير مفعّلة | `classifier.py` مستخدم من `parser.py` عبر `classify_all_errors()`، بينما `classification_map` في YAML غير مفعّل (تعليق تحذيري موجود) |
| أولوية `data/sources.json` | يغلب على `config.yaml` في تحديد مسارات اللوجات؛ احذفه بعد تعديل المسارات |
| false positives في إخفاء الأرقام | regex الأرقام (10–15 رقمًا) قد يخفي معرّفات معاملات طويلة ويحتاج اختبارًا على عينة لوجات العميل |
| واجهة Streamlit بدون Login | لا توجد مصادقة مستخدمين حاليًا |
| الـ Free Tier | `gemini-2.5-flash` بـ Free Tier قد يصل لحد الطلبات فيتحول لـ Demo Fallback تلقائياً |

---

## 12. قرارات التصميم الرئيسية

| القرار | السبب |
|---|---|
| **Read-Only بالكامل** | يقلل مخاطر الأمان ويمنع التعديل الخاطئ على الإنتاج |
| **Company-Agnostic** | نفس الكود يخدم أي شركة عبر `config.yaml` فقط |
| **Demo Fallback** | يضمن عمل النظام حتى عند انقطاع Gemini (429/504) |
| **Event ID ثابت** (SHA-1 من المحتوى) | يضمن استقرار المعرفات عبر جلسات متعددة |
| **`streamlit_app.py` في الجذر** | لأن Streamlit يضيف مجلد ملف التشغيل إلى `sys.path`، فنقله إلى مجلد فرعي يكسر استيراد `agent` و`config` و`log_engine` |
| **حارس الأسئلة الحساسة** | يمنع عرض PII حتى في Demo mode |
| **JSON Schema للجداول** | يمنع تقطع الجداول في ردود Gemini الطويلة |

---

## 13. فحص صحة النظام قبل التسليم

```
✅ python -m compileall (جميع ملفات .py)
✅ python -m app.doctor (PASS — 0 failures)
✅ import streamlit_app (OK)
✅ .env لا يُتتبع في Git
✅ logs/ لا تُتتبع في Git
✅ لا توجد مفاتيح API في الكود أو Git
```

---

*تم إعداد هذا التقرير في 28 نوفمبر 2026 بناءً على مراجعة كاملة للكود الفعلي.*
