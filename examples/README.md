# أمثلة ربط الشركات (`examples/`)

الغرض من هذا المجلد هو إثبات أن النظام **Company-Agnostic** بالكامل: يمكن ربطه بأي شركة وصيغة لوجات جديدة عبر ملف الإعدادات فقط دون تعديل كود بايثون.

## محتوى المجلد
- **`company_b/`**: قالب جاهز لشركة جديدة بصيغة لوجات مختلفة (`examples/company_b/logs/appserver01_app.log` و`dbserver01_query.json`) مع ملف إعدادها [config_company_b.yaml](company_b/config_company_b.yaml).

## استخدام المثال كقالب لشركة جديدة
1. انسخ `examples/company_b/config_company_b.yaml` فوق `config/config.yaml`.
2. عدّل `company_name` و`environment` ومسار اللوجات داخل `log_sources` إلى مجلد لوجات شركتك.
3. شغّل أمر الفحص للتأكد من قراءة المسار ونسبة التحليل:
   ```powershell
   .\.venv\Scripts\python.exe -m app.doctor
   ```
