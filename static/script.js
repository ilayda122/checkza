// ---------- Ortak yardımcılar ----------
const girisEkrani = document.getElementById("giris-ekrani");
const listeEkrani = document.getElementById("liste-ekrani");

async function istek(url, secenekler = {}) {
  const yanit = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...secenekler,
  });
  if (!yanit.ok) {
    let metin = "Bir şeyler ters gitti. Lütfen tekrar dene.";
    try {
      metin = (await yanit.json()).hata || metin;
    } catch (_) {}
    const hata = new Error(metin);
    hata.durum = yanit.status;
    throw hata;
  }
  return yanit.status === 204 ? null : yanit.json();
}

function ekranGoster(hangisi) {
  girisEkrani.hidden = hangisi !== "giris";
  listeEkrani.hidden = hangisi !== "liste";
}

// ---------- Giriş / kayıt ----------
const girisFormu = document.getElementById("giris-formu");
const girisBaslik = document.getElementById("giris-baslik");
const girisButonu = document.getElementById("giris-butonu");
const girisMesaj = document.getElementById("giris-mesaj");
const kullaniciAdiGirisi = document.getElementById("kullanici-adi");
const sifreGirisi = document.getElementById("sifre");
const sifreIpucu = document.getElementById("sifre-ipucu");
const degistirSoru = document.getElementById("degistir-soru");
const degistirButonu = document.getElementById("degistir-butonu");

let kayitModu = false;

function modAyarla(kayit) {
  kayitModu = kayit;
  girisBaslik.textContent = kayit ? "Kayıt Ol" : "Giriş Yap";
  girisButonu.textContent = kayit ? "Kayıt Ol" : "Giriş Yap";
  degistirSoru.textContent = kayit ? "Zaten hesabın var mı?" : "Hesabın yok mu?";
  degistirButonu.textContent = kayit ? "Giriş Yap" : "Kayıt Ol";
  sifreIpucu.hidden = !kayit;
  sifreGirisi.autocomplete = kayit ? "new-password" : "current-password";
  girisMesaj.hidden = true;
}

degistirButonu.addEventListener("click", () => modAyarla(!kayitModu));

girisFormu.addEventListener("submit", async (olay) => {
  olay.preventDefault();
  girisMesaj.hidden = true;
  girisButonu.disabled = true;
  try {
    const sonuc = await istek(kayitModu ? "/api/kayit" : "/api/giris", {
      method: "POST",
      body: JSON.stringify({
        kullanici_adi: kullaniciAdiGirisi.value,
        sifre: sifreGirisi.value,
      }),
    });
    sifreGirisi.value = "";
    await listeyiAc(sonuc.kullanici_adi);
  } catch (e) {
    girisMesaj.textContent = e.message;
    girisMesaj.hidden = false;
  } finally {
    girisButonu.disabled = false;
  }
});

document.getElementById("cikis-butonu").addEventListener("click", async () => {
  try {
    await istek("/api/cikis", { method: "POST" });
  } catch (_) {}
  liste.replaceChildren();
  modAyarla(false);
  ekranGoster("giris");
  kullaniciAdiGirisi.focus();
});

// ---------- Görev listesi ----------
const form = document.getElementById("gorev-formu");
const giris = document.getElementById("gorev-girisi");
const liste = document.getElementById("gorev-listesi");
const mesaj = document.getElementById("mesaj");
const bosMesaj = document.getElementById("bos-mesaj");
const kullaniciEtiketi = document.getElementById("kullanici-etiketi");

function hataGoster(metin) {
  mesaj.textContent = metin;
  mesaj.hidden = false;
}

function hataTemizle() {
  mesaj.hidden = true;
}

// Oturum süresi dolduysa giriş ekranına dön
function oturumKontrol(hata) {
  if (hata.durum === 401) {
    ekranGoster("giris");
    return true;
  }
  return false;
}

function gorevOge(gorev) {
  const li = document.createElement("li");
  li.className = "gorev" + (gorev.tamamlandi ? " tamam" : "");

  const kutu = document.createElement("input");
  kutu.type = "checkbox";
  kutu.checked = gorev.tamamlandi;
  kutu.setAttribute("aria-label", "Tamamlandı olarak işaretle: " + gorev.baslik);
  kutu.addEventListener("change", async () => {
    try {
      hataTemizle();
      await istek(`/api/gorevler/${gorev.id}`, {
        method: "PATCH",
        body: JSON.stringify({ tamamlandi: kutu.checked }),
      });
      li.classList.toggle("tamam", kutu.checked);
    } catch (e) {
      kutu.checked = !kutu.checked;
      if (!oturumKontrol(e)) hataGoster(e.message);
    }
  });

  const baslik = document.createElement("span");
  baslik.className = "baslik";
  baslik.textContent = gorev.baslik; // textContent: girilen metin HTML olarak çalışmaz

  const sil = document.createElement("button");
  sil.type = "button";
  sil.className = "buton sil";
  sil.textContent = "Görev Sil";
  sil.addEventListener("click", async () => {
    try {
      hataTemizle();
      await istek(`/api/gorevler/${gorev.id}`, { method: "DELETE" });
      li.remove();
      bosKontrol();
    } catch (e) {
      if (!oturumKontrol(e)) hataGoster(e.message);
    }
  });

  li.append(kutu, baslik, sil);
  return li;
}

function bosKontrol() {
  bosMesaj.hidden = liste.children.length > 0;
}

async function listeyiAc(kullaniciAdi) {
  kullaniciEtiketi.textContent = kullaniciAdi;
  hataTemizle();
  ekranGoster("liste");
  try {
    const gorevler = await istek("/api/gorevler");
    liste.replaceChildren(...gorevler.map(gorevOge));
    bosKontrol();
  } catch (e) {
    if (!oturumKontrol(e)) hataGoster(e.message);
  }
}

form.addEventListener("submit", async (olay) => {
  olay.preventDefault();
  try {
    hataTemizle();
    const gorev = await istek("/api/gorevler", {
      method: "POST",
      body: JSON.stringify({ baslik: giris.value }),
    });
    liste.append(gorevOge(gorev));
    giris.value = "";
    giris.focus();
    bosKontrol();
  } catch (e) {
    if (!oturumKontrol(e)) hataGoster(e.message);
  }
});

// ---------- Sayfa açılışı: zaten giriş yapılmış mı? ----------
(async function baslat() {
  try {
    const ben = await istek("/api/ben");
    await listeyiAc(ben.kullanici_adi);
  } catch (_) {
    modAyarla(false);
    ekranGoster("giris");
  }
})();
