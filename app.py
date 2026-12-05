import os
import re
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from functools import wraps
from pathlib import Path

from flask import Flask, g, jsonify, request, send_from_directory, session
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

BASE = Path(__file__).parent
DB_YOLU = BASE / "nexora.db"
ANAHTAR_DOSYASI = BASE / "secret.key"

# DATABASE_URL tanımlıysa PostgreSQL (internetteki kalıcı veritabanı),
# tanımlı değilse bilgisayarındaki SQLite dosyası kullanılır.
DATABASE_URL = os.environ.get("DATABASE_URL")
POSTGRES = bool(DATABASE_URL)

if POSTGRES:
    import psycopg
    from psycopg.rows import dict_row

    BENZERSIZLIK_HATASI = psycopg.errors.UniqueViolation
else:
    BENZERSIZLIK_HATASI = sqlite3.IntegrityError

app = Flask(__name__, static_folder="static", static_url_path="/static")

# Yayında (Render) istek bir ara sunucudan geçer. ProxyFix, ziyaretçinin gerçek IP'sini
# ara sunucunun eklediği başlıktan güvenli şekilde okur (giriş denemesi sınırı için lazım).
if os.environ.get("PRODUCTION") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)


# ---------- Gizli anahtar (oturum çerezlerini imzalar) ----------
def gizli_anahtari_al():
    """Önce ortam değişkenine bakar (yayında bunu kullanıyoruz).
    Yoksa bilgisayarında bir kez üretip secret.key dosyasına kaydeder."""
    ortam = os.environ.get("SECRET_KEY")
    if ortam:
        return ortam
    if not ANAHTAR_DOSYASI.exists():
        ANAHTAR_DOSYASI.write_text(secrets.token_hex(32))
    return ANAHTAR_DOSYASI.read_text().strip()


app.config.update(
    SECRET_KEY=gizli_anahtari_al(),
    SESSION_COOKIE_HTTPONLY=True,   # JavaScript çereze erişemez
    SESSION_COOKIE_SAMESITE="Lax",  # başka sitelerden gelen istekler çerezi taşımaz
    SESSION_COOKIE_SECURE=os.environ.get("PRODUCTION") == "1",  # yayında sadece https
    MAX_CONTENT_LENGTH=16 * 1024,   # gelen istek en fazla 16 KB
)


# ---------- Veritabanı ----------
def baglanti_ac():
    if POSTGRES:
        return psycopg.connect(DATABASE_URL, row_factory=dict_row)
    baglanti = sqlite3.connect(DB_YOLU)
    baglanti.row_factory = sqlite3.Row
    baglanti.execute("PRAGMA foreign_keys = ON")
    return baglanti


def db():
    """İstek başına tek bir veritabanı bağlantısı açar."""
    if "db" not in g:
        g.db = baglanti_ac()
    return g.db


def calistir(sql, parametreler=()):
    """Sorguları yazarken ? kullanıyoruz; PostgreSQL için %s'e çeviriyoruz."""
    if POSTGRES:
        sql = sql.replace("?", "%s")
    return db().execute(sql, parametreler)


@app.teardown_appcontext
def baglantiyi_kapat(_hata):
    baglanti = g.pop("db", None)
    if baglanti is not None:
        baglanti.close()


TABLOLAR_POSTGRES = [
    """
    CREATE TABLE IF NOT EXISTS kullanicilar (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        kullanici_adi TEXT NOT NULL,
        sifre_ozeti TEXT NOT NULL,
        olusturma_tarihi TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS gorevler (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        kullanici_id BIGINT NOT NULL
            REFERENCES kullanicilar(id) ON DELETE CASCADE,
        baslik TEXT NOT NULL,
        tamamlandi INTEGER NOT NULL DEFAULT 0
    )
    """,
]

TABLOLAR_SQLITE = [
    """
    CREATE TABLE IF NOT EXISTS kullanicilar (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kullanici_adi TEXT NOT NULL,
        sifre_ozeti TEXT NOT NULL,
        olusturma_tarihi TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS gorevler (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kullanici_id INTEGER NOT NULL
            REFERENCES kullanicilar(id) ON DELETE CASCADE,
        baslik TEXT NOT NULL,
        tamamlandi INTEGER NOT NULL DEFAULT 0
    )
    """,
]

# Kullanıcı adı büyük/küçük harfe bakmadan benzersiz olsun (Ali = ali)
BENZERSIZ_INDEKS = (
    "CREATE UNIQUE INDEX IF NOT EXISTS kullanici_adi_benzersiz "
    "ON kullanicilar (LOWER(kullanici_adi))"
)


def veritabani_hazirla():
    baglanti = baglanti_ac()
    try:
        for sorgu in (TABLOLAR_POSTGRES if POSTGRES else TABLOLAR_SQLITE):
            baglanti.execute(sorgu)
        baglanti.execute(BENZERSIZ_INDEKS)
        baglanti.commit()
    finally:
        baglanti.close()


def gorev_sozluge(satir):
    return {
        "id": satir["id"],
        "baslik": satir["baslik"],
        "tamamlandi": bool(satir["tamamlandi"]),
    }


# ---------- Giriş denemesi sınırı (şifre tahmin saldırılarına karşı) ----------
BASARISIZ_DENEMELER = defaultdict(deque)
PENCERE_SANIYE = 10 * 60
EN_FAZLA_DENEME = 10


def cok_fazla_deneme(ip):
    simdi = time.time()
    kuyruk = BASARISIZ_DENEMELER[ip]
    while kuyruk and simdi - kuyruk[0] > PENCERE_SANIYE:
        kuyruk.popleft()
    return len(kuyruk) >= EN_FAZLA_DENEME


# ---------- Giriş kontrolü ----------
def giris_gerekli(islev):
    @wraps(islev)
    def sarmalayici(*args, **kwargs):
        if "kullanici_id" not in session:
            return jsonify({"hata": "Devam etmek için giriş yapın."}), 401
        return islev(*args, **kwargs)

    return sarmalayici


KULLANICI_ADI_KURALI = re.compile(r"^[A-Za-z0-9_]{3,30}$")


# ---------- Hesap API'si ----------
@app.post("/api/kayit")
def kayit():
    veri = request.get_json(silent=True) or {}
    kullanici_adi = str(veri.get("kullanici_adi", "")).strip()
    sifre = str(veri.get("sifre", ""))

    if not KULLANICI_ADI_KURALI.match(kullanici_adi):
        return jsonify({"hata": "Kullanıcı adı 3-30 karakter olmalı; sadece harf, rakam ve _ kullanılabilir."}), 400
    if len(sifre) < 8:
        return jsonify({"hata": "Şifre en az 8 karakter olmalı."}), 400
    if len(sifre) > 128:
        return jsonify({"hata": "Şifre en fazla 128 karakter olabilir."}), 400

    try:
        yeni_id = calistir(
            "INSERT INTO kullanicilar (kullanici_adi, sifre_ozeti) VALUES (?, ?) RETURNING id",
            (kullanici_adi, generate_password_hash(sifre)),
        ).fetchone()["id"]
    except BENZERSIZLIK_HATASI:
        db().rollback()
        return jsonify({"hata": "Bu kullanıcı adı alınmış. Başka bir ad dene."}), 409

    # Yeni üyeye başlangıç görevleri (Tkinter sürümündeki gibi)
    for baslik in ("Ders çalış", "Spor yap", "Kitap oku"):
        calistir(
            "INSERT INTO gorevler (kullanici_id, baslik) VALUES (?, ?)",
            (yeni_id, baslik),
        )
    db().commit()

    session.clear()
    session["kullanici_id"] = yeni_id
    session["kullanici_adi"] = kullanici_adi
    return jsonify({"kullanici_adi": kullanici_adi}), 201


@app.post("/api/giris")
def giris():
    ip = request.remote_addr or "bilinmiyor"
    if cok_fazla_deneme(ip):
        return jsonify({"hata": "Çok fazla başarısız deneme. Birkaç dakika sonra tekrar dene."}), 429

    veri = request.get_json(silent=True) or {}
    kullanici_adi = str(veri.get("kullanici_adi", "")).strip()
    sifre = str(veri.get("sifre", ""))

    satir = calistir(
        "SELECT * FROM kullanicilar WHERE LOWER(kullanici_adi) = LOWER(?)",
        (kullanici_adi,),
    ).fetchone()

    if satir is None or not check_password_hash(satir["sifre_ozeti"], sifre):
        BASARISIZ_DENEMELER[ip].append(time.time())
        return jsonify({"hata": "Kullanıcı adı veya şifre hatalı."}), 401

    BASARISIZ_DENEMELER.pop(ip, None)
    session.clear()
    session["kullanici_id"] = satir["id"]
    session["kullanici_adi"] = satir["kullanici_adi"]
    return jsonify({"kullanici_adi": satir["kullanici_adi"]})


@app.post("/api/cikis")
def cikis():
    session.clear()
    return "", 204


@app.get("/api/ben")
def ben():
    if "kullanici_id" not in session:
        return jsonify({"hata": "Giriş yapılmamış."}), 401
    return jsonify({"kullanici_adi": session["kullanici_adi"]})


# ---------- Görev API'si (her kullanıcı sadece kendi görevlerini görür) ----------
@app.get("/api/gorevler")
@giris_gerekli
def gorevleri_listele():
    satirlar = calistir(
        "SELECT * FROM gorevler WHERE kullanici_id = ? ORDER BY id",
        (session["kullanici_id"],),
    ).fetchall()
    return jsonify([gorev_sozluge(s) for s in satirlar])


@app.post("/api/gorevler")
@giris_gerekli
def gorev_ekle():
    veri = request.get_json(silent=True) or {}
    baslik = str(veri.get("baslik", "")).strip()
    if not baslik:
        return jsonify({"hata": "Lütfen bir görev girin."}), 400
    if len(baslik) > 200:
        return jsonify({"hata": "Görev en fazla 200 karakter olabilir."}), 400

    satir = calistir(
        "INSERT INTO gorevler (kullanici_id, baslik) VALUES (?, ?) RETURNING *",
        (session["kullanici_id"], baslik),
    ).fetchone()
    db().commit()
    return jsonify(gorev_sozluge(satir)), 201


@app.patch("/api/gorevler/<int:gorev_id>")
@giris_gerekli
def gorev_guncelle(gorev_id):
    veri = request.get_json(silent=True) or {}
    tamamlandi = 1 if veri.get("tamamlandi") else 0
    satir = calistir(
        "UPDATE gorevler SET tamamlandi = ? WHERE id = ? AND kullanici_id = ? RETURNING *",
        (tamamlandi, gorev_id, session["kullanici_id"]),
    ).fetchone()
    db().commit()
    if satir is None:
        return jsonify({"hata": "Görev bulunamadı."}), 404
    return jsonify(gorev_sozluge(satir))


@app.delete("/api/gorevler/<int:gorev_id>")
@giris_gerekli
def gorev_sil(gorev_id):
    imlec = calistir(
        "DELETE FROM gorevler WHERE id = ? AND kullanici_id = ?",
        (gorev_id, session["kullanici_id"]),
    )
    db().commit()
    if imlec.rowcount == 0:
        return jsonify({"hata": "Görev bulunamadı."}), 404
    return "", 204


# ---------- Sayfa ----------
@app.get("/")
def ana_sayfa():
    return send_from_directory(app.static_folder, "index.html")


veritabani_hazirla()

if __name__ == "__main__":
    app.run(debug=True)
