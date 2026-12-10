# النشر المجاني: GitHub + Render + Supabase

- **GitHub**: مكان الكود. (GitHub Pages لا يشغّل تطبيقات Python، لذلك يُستخدم مع Render.)
- **Render (الخطة المجانية)**: يسحب الكود من GitHub تلقائياً ويشغّل المنصة.
- **Supabase (الخطة المجانية)**: قاعدة البيانات PostgreSQL، وتخزين الملفات (Storage) حتى لا تضيع الملفات عند إعادة التشغيل.

## 1) Supabase
1. أنشئ حساباً في supabase.com ثم **New project**. اختر المنطقة **Frankfurt (eu-central-1)**، واكتب كلمة مرور للقاعدة **من حروف وأرقام إنجليزية فقط** (بدون رموز) واحفظها.
2. من زر **Connect** أعلى الصفحة اختر **Session pooler** وانسخ الرابط. شكله:
   `postgresql://postgres.<ref>:[YOUR-PASSWORD]@aws-0-eu-central-1.pooler.supabase.com:5432/postgres`
   ضع كلمة المرور مكان `[YOUR-PASSWORD]`. هذا هو `DATABASE_URL`.
   (لا تستخدم Direct connection لأنه IPv6 فقط، ولا Transaction pooler على المنفذ 6543.)
3. من **Project Settings ← Data API** انسخ **Project URL** (`https://<ref>.supabase.co`) = `SUPABASE_URL`.
4. من **Project Settings ← API Keys** انسخ **Secret key** (`sb_secret_...`) = `SUPABASE_SECRET_KEY`. (إن لم تظهر فاستخدم مفتاح `service_role` القديم.) هذا المفتاح سري: لا تضعه في GitHub.
5. لا حاجة لإنشاء Bucket: المنصة تنشئ Bucket خاصاً باسم `archive` عند أول تشغيل.

## 2) GitHub
ارفع محتوى المجلد (بما فيه `render.yaml` و`scripts/start-single.sh`) إلى مستودع **خاص (Private)**.

## 3) Render
1. سجّل في render.com بحساب GitHub.
2. **New ← Blueprint** واختر المستودع. سيقرأ `render.yaml` وينشئ خدمة `dam-archive` على الخطة المجانية.
3. سيطلب القيم التالية فالصقها:

| المتغير | القيمة |
|---|---|
| `DATABASE_URL` | رابط Session pooler من الخطوة 1-2 |
| `SUPABASE_URL` | Project URL |
| `SUPABASE_SECRET_KEY` | Secret key |
| `ADMIN_EMAIL` | بريد مدير المجموعة الأول |
| `ADMIN_PASSWORD` | كلمة مرور قوية له |

باقي المتغيرات مضبوطة تلقائياً (`SECRET_KEY` يُولَّد عشوائياً). بعد اكتمال البناء (5 إلى 10 دقائق أول مرة) يظهر الرابط بالشكل `https://dam-archive.onrender.com`.

- `SEED_DEMO=1` يحمّل بيانات «مجموعة دام القابضة» التجريبية مرة واحدة (كلمة مرور الحسابات التجريبية `Demo@12345`). قبل الاستخدام الحقيقي غيّره إلى `0` واحذف الحسابات التجريبية.
- كل `git push` إلى المستودع يعيد النشر تلقائياً.

## حدود الخطة المجانية
- **Render**: 512 MB ذاكرة و0.1 معالج. تنام الخدمة بعد 15 دقيقة بلا زيارات، وأول فتح بعدها يأخذ قرابة دقيقة. 750 ساعة شهرياً (تكفي خدمة واحدة طوال الشهر). القرص مؤقت (لذلك الملفات في Supabase). لا يُسمح بالبريد عبر المنافذ 465 و587، فتنبيهات البريد تحتاج مزوّداً يدعم المنفذ 2525 (مثل Brevo). الـ OCR بطيء على 0.1 معالج.
- **Supabase**: قاعدة 500 MB، ملفات 1 GB، حد الملف الواحد 50 MB، 5 GB نقل شهرياً، لا نسخ احتياطية تلقائية، ويتوقف المشروع بعد أسبوع بلا نشاط (يُعاد تشغيله من لوحة Supabase).
- النسخ الاحتياطي الليلي معطّل (`BACKUP_KEEP=0`) لأن قرص Render مؤقت.

## للترقية لاحقاً
Render Starter (7$ شهرياً) يلغي النوم ويرفع الأداء، وSupabase Pro (25$ شهرياً) يرفع المساحة ويضيف نسخاً احتياطية يومية. لا يتغير شيء في الكود.
