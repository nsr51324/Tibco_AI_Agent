# TIBCO AI Log Assistant (Read-Only)

مساعد ذكي لتحليل لوجات **TIBCO BW5 / EMS / Hawk / Linux** بنمط **Read-Only بالكامل**؛ يعتمد على **Python** و**Streamlit** و**Google Gemini API** (عبر Function Calling) لتشغيل أدوات بحث محددة (`get_last_logs`، `search_logs`، `get_logs_by_date`، `get_incident_window`، `search_runbooks`) فوق ملفات اللوج ووثائق `data/runbooks/` المحلية دون أي صلاحيات تعديل أو تنفيذ أوامر على السيرفرات.

صُمّم النظام ليكون **Company-Agnostic** عبر ملف إعدادات موحد ([config/config.yaml](config/config.yaml)) وقالب توجيهات ([config/prompt_template.yaml](config/prompt_template.yaml))، مع إخفاء تلقائي للبيانات الحساسة (Redaction)، وحارسَين للحماية: **حارس الأوامر التدميرية** (يرفض restart/delete/purge/...) و**حارس بيانات العملاء والأسرار** (يرفض طلبات أرقام الهاتف/MSISDN/كلمات المرور/API keys/بيانات العملاء — بالعربي والإنجليزي)، وإخراج جداول مقارنة مهيكلة عبر JSON Schema لتفادي تقطع الجداول، وآلية **Demo Fallback** تُرجع اللوجات الحقيقية عبر أدوات بايثون عند تعذّر الاتصال بـ Gemini (مثل `429` أو `504`).

---

## هيكل المشروع

```text
tibco_ai_agent_mvp/
├── streamlit_app.py       # واجهة الويب الرئيسية (Chat + Live Logs + Settings)
├── run_ui.ps1             # سكربت تشغيل Streamlit على Windows (127.0.0.1:8505)
├── run_ui.sh              # سكربت تشغيل Streamlit على Linux (127.0.0.1:8505)
├── requirements.txt       # اعتمادات بايثون المطلوبة بإصدارات مثبتة
├── .env.example           # نموذج متغيرات البيئة (بدون أسرار حقيقية)
├── .gitignore             # يستثني .env و.venv/ وlogs/ و__pycache__/ وdata/sources.json
├── agent/                 # منطق الـ Agent: Gemini loop، الأدوات المسموحة، الـ prompts، والـ audit
├── app/                   # أداة فحص صحة النظام (python -m app.doctor)
├── config/                # قراءة config.yaml و.env وقالب prompt_template.yaml
├── data/                  # sample_logs/ (للقراءة فقط) + runbooks/ + sources.json (يُولّد تلقائياً)
├── docs/                  # التوثيق الفني وتقارير التسليم (DOCUMENTATION.md)
├── examples/              # قالب إعدادات ولوجات لشركة جديدة (company_b — انظر examples/README.md)
├── integrations/          # إدارة مصادر اللوجات وفحص الاتصال السلبي بـ EMS (TCP/TLS)
├── knowledge_base/        # محرك بحث كلمات مفتاحية في data/runbooks/ (مربوط بالشات عبر search_runbooks)
├── log_engine/            # محلل اللوجات (parser)، التصنيف (classifier)، الإخفاء (redaction)، والبحث
└── logs/                  # سجل تدقيق الـ agent نفسه (audit.jsonl) وبيتولد تلقائياً، وهو مش لوجات TIBCO (لوجات TIBCO في data/sample_logs/ أو المسار المحدد في config.yaml)
```

---

## التنصيب والتشغيل (Windows)

1. تأكد من وجود **Python 3.10+** (تم الاختبار على `3.10.4`) وإنشاء البيئة الافتراضية وتثبيت الاعتمادات:
   ```powershell
   py -3.10 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```

2. أنشئ ملف `.env` من النموذج وضع مفتاح `GEMINI_API_KEY`:
   ```powershell
   Copy-Item .env.example .env
   ```

3. افحص جاهزية النظام:
   ```powershell
   .\.venv\Scripts\python.exe -m app.doctor
   ```

4. شغّل واجهة المستخدم عبر السكربت المخصص:
   - على **Windows**:
     ```powershell
     .\run_ui.ps1
     ```
   - على **Linux**:
     ```bash
     chmod +x run_ui.sh && ./run_ui.sh
     ```
   أو مباشرة:
   ```powershell
   .\.venv\Scripts\python.exe -m streamlit run streamlit_app.py --server.address 127.0.0.1 --server.port 8505
   ```
   ثم افتح المتصفح على: `http://127.0.0.1:8505`

---

## ربط شركة جديدة في 5 خطوات عبر `config/config.yaml`

1. افتح [config/config.yaml](config/config.yaml) وعدّل `company_name` و`environment` (مثلاً `PRODUCTION`) و`timezone`.
2. في `log_sources`، ضع اسم المصدر ومسار مجلد اللوجات (`path`) والامتدادات المدعومة (`extensions` مثل `[".log", ".txt", ".out", ".json"]`).
3. تأكد من نموذج الذكاء الاصطناعي في قسم `llm.model` (مثلاً `gemini-2.5-flash`) وتأكد أن `GEMINI_API_KEY` مضبوط في `.env`.
4. إذا كان لديك `data/sources.json` قديم من تجربة سابقة، احذفه أو حدّثه من صفحة **Settings** في الواجهة ليُعاد توليده وفق الإعدادات الجديدة.
5. شغّل الفحص للتأكد من قراءة المسار ونسبة التحليل:
   ```powershell
   .\.venv\Scripts\python.exe -m app.doctor
   ```
   *(راجع مثال شركة أخرى جاهز في [examples/company_b/config_company_b.yaml](examples/company_b/config_company_b.yaml))*.

---

## فحص صحة النظام

```powershell
.\.venv\Scripts\python.exe -m app.doctor
```

---

## أخطاء شائعة وحلولها

| المشكلة | السبب | الحل |
|---|---|---|
| `HTTP 429` / نفاد حصة Gemini | تجاوز حد Free Tier في Google AI Studio | يعيد النظام المحاولة مرتين (`2s`, `4s`) ثم ينتقل تلقائياً لـ **Demo Fallback** ويعرض اللوجات الحقيقية بدون هلوسة. |
| انقطاع الشبكة أو `HTTP 504` | مهلة `60000ms` أو غياب اتصال الإنترنت | يعمل **Demo Fallback** بنفس الطريقة؛ أو بدّل الموديل في `config/config.yaml`. |
| `No log records were loaded` | مسار غير موجود في `data/sources.json` أو `config.yaml` | تحقق من المسار في صفحة **Settings** (`Test Connection`) أو شغّل `python -m app.doctor`. |
| عدم تغير الموديل بعد تعديل `.env` | `effective_model_name()` يقرأ `config.yaml` أولاً | عدّل `llm.model` داخل `config/config.yaml` مباشرة. |

---

## حدود ومشاكل معروفة (من الكود الفعلي)

- **توليد `data/sources.json`:** يُنشأ تلقائياً في المرة الأولى من `config.yaml` وهو خارج Git؛ وجوده يغلب في تحديد مسارات اللوجات حتى لو عُدّل `config.yaml` لاحقاً.
- **أولوية `.env` مقابل `config.yaml`:** في `config/__init__.py`، يغلب `.env` على `KNOWLEDGE_DIR` و`LOG_DIR`، بينما يغلب `config.yaml` على اسم الموديل (`effective_model_name()`).
- **دوال موجودة وغير مستخدمة حالياً:** `classify_error()` في `log_engine/classifier.py` و`get_ems_status()` في `integrations/ems_connector.py` (موجودة للاستخدام المستقبلي).
- **الاتصال الحي:** لا يوجد اتصال حي بـ EMS/Hawk/BW5 أو مصادقة مستخدمين، والنظام Read-Only بالكامل.

---

## ملاحظات التسليم

- **أولوية `data/sources.json`:** ملف `data/sources.json` يغلب على `config/config.yaml` في تحديد مسارات اللوجات؛ احذفه بعد تعديل المسارات في `config.yaml` ليُعاد توليده تلقائياً.
- **اختبار إخفاء الأرقام (Redaction):** الـ regex الخاص بإخفاء الأرقام (10–15 رقمًا في `log_engine/redaction.py`) قد يولّد false positives (مثل معرّفات المعاملات الطويلة)، ويحتاج اختبارًا على عيّنة لوجات العميل قبل الاعتماد الكامل.
- **واجهة بدون تسجيل دخول:** واجهة Streamlit تعمل حاليًا بدون مصادقة مستخدمين (Login)، ويُراعى نشرها داخل شبكة داخلية آمنة.
- **بيئة التشغيل:** التشغيل الحالي مُجهّز ومختبر على **Windows** (`run_ui.ps1`) مع توفير `run_ui.sh` لبيئة Linux بنفس الإعدادات.

للتفاصيل المعمارية الكاملة راجع [docs/DOCUMENTATION.md](docs/DOCUMENTATION.md).
