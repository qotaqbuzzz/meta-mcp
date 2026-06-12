"""
carousel_tool.py  —  Threads Carousel Generator for @tax.aii
Usage:
    python carousel_tool.py <input.json>

JSON structure:
{
  "caption":   "Post caption text",
  "theme":     "teal",          // teal | gold | red | blue
  "hashtags":  "#тег1 #тег2",
  "slides": [
    { "type": "cover",
      "pill": "Tag text",
      "headline": "Big headline line1\nline2",
      "subheadline": "Sub",
      "cta": "Подробнее ↓",
      "footer_note": "Листайте..." },

    { "type": "comparison",
      "title": "Что изменилось", "subtitle": "с 2026",
      "left":  { "label":"Было", "value":"12%", "detail":"...", "detail2":"78 млн ₸" },
      "right": { "label":"Стало","value":"16%", "detail":"...", "detail2":"43 млн ₸" },
      "warning": "Предупреждение" },

    { "type": "list",
      "title": "Эти режимы", "subtitle": "больше не существуют",
      "subtitle_color": "red",
      "items": [ {"icon":"❌","name":"Название","desc":"Описание","color":"red"} ],
      "note": "Примечание" },

    { "type": "table",
      "title": "Новые", "subtitle": "3 режима СНР", "subtext": "Выберите свой",
      "rows": [ {"num":"1","name":"Название","detail":"Детали","badge":"3%","color":"teal"} ],
      "note": "Примечание" },

    { "type": "checklist",
      "title": "Чек-лист", "subtitle": "по НДС 2026",
      "subtext": "Сохраните и проверьте ✅",
      "items": [ {"main":"Главный пункт","sub":"Детали"} ] },

    { "type": "banned",
      "pill": "⚠  Запрет",
      "title": "Кому нельзя", "highlight": "упрощенку",
      "rows": [ {"icon":"📊","name":"Название","code":"69202"} ],
      "footer": "Итог" },

    { "type": "cta",
      "emoji": "💬",
      "headline": "Вопрос?", "headline2": "Вторая строка?",
      "subtext": "Пояснение", "subtext2": "Вторая строка",
      "cta_box": "«Напишите в комментарии»",
      "footer": "@tax.aii • AI-бухгалтер для РК • 📌 Сохраните" }
  ]
}
"""

import sys, json, time, os, requests
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1080
BG   = (8, 15, 14)

THEMES = {
    "teal": (0, 229, 180),
    "gold": (255, 184, 0),
    "red":  (255, 107, 107),
    "blue": (0, 200, 255),
}

WHITE = (255, 255, 255)
GREY  = (120, 130, 128)
FONTS = "C:/Windows/Fonts/"


def F(size, w="regular"):
    names = {"black":"segoeuib.ttf","bold":"segoeuib.ttf",
             "semibold":"seguisb.ttf","regular":"segoeui.ttf","light":"segoeuil.ttf"}
    for n in [names.get(w,"segoeui.ttf"), "arialbd.ttf" if w in("black","bold","semibold") else "arial.ttf"]:
        try: return ImageFont.truetype(FONTS+n, size)
        except: pass
    return ImageFont.load_default()


def new_slide():
    return Image.new("RGB", (W,H), BG)


def D(img):
    return ImageDraw.Draw(img, "RGBA")


def glow(img, cx, cy, color, radius=400, strength=28):
    g = Image.new("RGBA", (W,H), (0,0,0,0))
    gd = ImageDraw.Draw(g)
    for r in range(radius, 0, -10):
        a = int(strength*(1-r/radius)**1.8)
        gd.ellipse([cx-r, cy-r, cx+r, cy+r], fill=(*color, a))
    return Image.alpha_composite(img.convert("RGBA"), g).convert("RGB")


def card(d, x, y, w, h, color, fa=18, ba=70, radius=22):
    d.rounded_rectangle([x, y, x+w, y+h], radius=radius,
                         fill=(*color, fa), outline=(*color, ba), width=1)


def pill(d, x, y, text, color):
    tw = int(d.textlength(text, font=F(18,"semibold")))
    card(d, x, y, tw+40, 46, color, fa=28, ba=90, radius=23)
    d.text((x+20, y+13), text, font=F(18,"semibold"), fill=color)


def brand_bar(d, n, total, accent):
    d.text((64,58), "tax", font=F(24,"bold"), fill=accent)
    d.text((108,58), ".ai", font=F(24,"bold"), fill=(160,170,168))
    d.text((W-130,62), f"{n:02d} / {total:02d}", font=F(20), fill=(90,100,98))


def divider(d, y):
    d.line([(64,y),(W-64,y)], fill=(50,60,58), width=1)


def cx_text(d, y, text, font, fill):
    w = d.textlength(text, font=font)
    d.text(((W-w)//2, y), text, font=font, fill=fill)


def color_for(name, accent):
    m = {"teal":(0,229,180),"gold":(255,184,0),"red":(255,107,107),"blue":(0,200,255),"accent":accent}
    return m.get(name, accent)


# ── Renderers ──────────────────────────────────────────────────────────

def render_cover(d, img, s, accent, n, total):
    img = glow(img, -80,-80, accent, 600, 35)
    img = glow(img, W+80,H+80, (255,184,0), 500, 18)
    d = D(img)
    brand_bar(d, n, total, accent)
    y = 148
    if s.get("pill"):
        pill(d, 64, y, s["pill"], accent)
        y = 220
    for line in s.get("headline","").split("\n"):
        d.text((64, y), line, font=F(90,"black"), fill=WHITE)
        y += 100
    if s.get("subheadline"):
        d.text((64, y+10), s["subheadline"], font=F(36,"semibold"), fill=(190,200,198))
        y += 56
    if s.get("cta"):
        d.text((64, y+20), s["cta"], font=F(40,"black"), fill=(255,184,0))
    divider(d, H-106)
    d.text((64,H-86), s.get("footer_note","Листайте — разбираем по слайдам"), font=F(20), fill=(75,85,83))
    return img


def render_comparison(d, img, s, accent, n, total):
    img = glow(img, W,0, (0,180,255), 400, 18)
    d = D(img)
    brand_bar(d, n, total, accent)
    d.text((64,130), s.get("title",""), font=F(52,"black"), fill=WHITE)
    if s.get("subtitle"):
        d.text((64,194), s["subtitle"], font=F(52,"black"), fill=accent)
    L, R = s.get("left",{}), s.get("right",{})
    cw = (W-128-24)//2
    card(d, 64,     290, cw, 310, (80,80,80), fa=12, ba=40)
    card(d, 64+cw+24, 290, cw, 310, accent,   fa=12, ba=60)
    for bx, dat, fc, vc in [
        (88, L, (120,120,120), (100,100,100)),
        (88+cw+24, R, accent, WHITE)
    ]:
        d.text((bx,310), dat.get("label",""), font=F(16,"bold"),   fill=fc)
        d.text((bx,338), dat.get("value",""), font=F(86,"black"),  fill=vc)
        d.text((bx,440), dat.get("detail",""),  font=F(21,"semibold"), fill=(180,190,188) if vc==WHITE else (100,100,100))
        d.text((bx,472), dat.get("detail2",""), font=F(25,"bold"),     fill=(0,200,255) if vc==WHITE else (100,110,108))
    if s.get("warning"):
        card(d, 64,626, W-128,76, (255,80,80), fa=10, ba=50)
        d.text((88,645), "⚠  "+s["warning"], font=F(22,"semibold"), fill=(255,150,150))
    return img


def render_list(d, img, s, accent, n, total):
    img = glow(img, W+80,-80, (255,80,80), 420, 20)
    d = D(img)
    brand_bar(d, n, total, accent)
    d.text((64,130), s.get("title",""), font=F(52,"black"), fill=WHITE)
    if s.get("subtitle"):
        sc = color_for(s.get("subtitle_color","red"), accent)
        d.text((64,194), s["subtitle"], font=F(52,"black"), fill=sc)
    y = 274
    for item in s.get("items",[])[:5]:
        c = color_for(item.get("color","red"), accent)
        card(d, 64,y, W-128,88, c, fa=10, ba=45)
        card(d, 80,y+22, 42,44, c, fa=38, ba=95, radius=10)
        d.text((89,y+29), item.get("icon","•"), font=F(18), fill=c)
        d.text((134,y+11), item.get("name",""), font=F(25,"bold"), fill=(255,150,150) if item.get("color")=="red" else WHITE)
        d.text((134,y+45), item.get("desc",""), font=F(17), fill=(140,150,148))
        y += 100
    if s.get("note"):
        card(d, 64,y+4, W-128,66, (255,184,0), fa=12, ba=55)
        d.text((88,y+20), "⚠  "+s["note"], font=F(19,"semibold"), fill=(255,184,0))
    return img


def render_table(d, img, s, accent, n, total):
    img = glow(img, 0,H, accent, 600, 24)
    d = D(img)
    brand_bar(d, n, total, accent)
    title_w = int(d.textlength(s.get("title","")+" ", font=F(52,"black")))
    d.text((64,130), s.get("title",""), font=F(52,"black"), fill=WHITE)
    if s.get("subtitle"):
        d.text((64+title_w,130), s["subtitle"], font=F(52,"black"), fill=accent)
    if s.get("subtext"):
        d.text((64,198), s["subtext"], font=F(21), fill=GREY)
    y = 268 if s.get("subtext") else 218
    for row in s.get("rows",[])[:4]:
        c = color_for(row.get("color","accent"), accent)
        card(d, 64,y, W-128,126, c, fa=12, ba=50)
        d.text((92,y+28), row.get("num",""), font=F(58,"black"), fill=c)
        d.line([(175,y+22),(175,y+102)], fill=(60,70,68), width=1)
        d.text((198,y+24), row.get("name",""),   font=F(26,"bold"), fill=WHITE)
        d.text((198,y+62), row.get("detail",""), font=F(19),        fill=(140,150,148))
        badge = row.get("badge","")
        if badge:
            bw = int(d.textlength(badge, font=F(20,"bold")))+28
            bx = W-88-bw
            card(d, bx,y+38, bw,46, c, fa=28, ba=100, radius=22)
            d.text((bx+14,y+50), badge, font=F(20,"bold"), fill=c)
        y += 140
    if s.get("note"):
        card(d, 64,y+4, W-128,62, accent, fa=10, ba=50)
        d.text((88,y+18), "✓  "+s["note"], font=F(19,"semibold"), fill=accent)
    return img


def render_checklist(d, img, s, accent, n, total):
    img = glow(img, W//2,H+80, accent, 600, 20)
    d = D(img)
    brand_bar(d, n, total, accent)
    title_w = int(d.textlength(s.get("title","")+" ", font=F(52,"black")))
    d.text((64,130), s.get("title",""), font=F(52,"black"), fill=WHITE)
    if s.get("subtitle"):
        d.text((64+title_w,130), s["subtitle"], font=F(52,"black"), fill=accent)
    if s.get("subtext"):
        d.text((64,198), s["subtext"], font=F(21), fill=GREY)
    y = 268 if s.get("subtext") else 218
    for item in s.get("items",[])[:5]:
        divider(d, y+58)
        d.ellipse([64,y+6, 108,y+50], fill=(*accent,25), outline=(*accent,90), width=1)
        d.text((76,y+13), "✓", font=F(22,"bold"), fill=accent)
        d.text((126,y+6),  item.get("main",""), font=F(25,"bold"), fill=WHITE)
        d.text((126,y+38), item.get("sub",""),  font=F(18),        fill=(130,140,138))
        y += 82
    return img


def render_banned(d, img, s, accent, n, total):
    RED_ = (255,107,107)
    img = glow(img, W+80,-80, RED_, 460, 26)
    d = D(img)
    brand_bar(d, n, total, accent)
    if s.get("pill"):
        pill(d, 64,130, s["pill"], RED_)
    d.text((64,194), s.get("title",""), font=F(58,"black"), fill=WHITE)
    y_hl = 262
    if s.get("highlight"):
        d.text((64,y_hl), s["highlight"], font=F(58,"black"), fill=RED_)
    y_start = 358 if s.get("highlight") else 282
    rows = s.get("rows",[])
    card(d, 64,y_start, W-128, len(rows)*96+12, (50,50,50), fa=22, ba=32)
    y = y_start+10
    for i, row in enumerate(rows[:5]):
        card(d, 80,y, 42,44, RED_, fa=24, ba=65, radius=10)
        d.text((88,y+8), row.get("icon","•"), font=F(22), fill=RED_)
        d.text((138,y+9), row.get("name",""), font=F(24,"bold"), fill=(255,145,145))
        code = row.get("code","")
        if code:
            cw_ = int(d.textlength(code, font=F(16,"semibold")))+20
            cx__ = W-88-cw_
            card(d, cx__,y+8, cw_,30, (50,50,50), fa=180, ba=100, radius=8)
            d.text((cx__+10,y+13), code, font=F(16,"semibold"), fill=(100,110,108))
        if i < len(rows)-1:
            d.line([(80,y+56),(W-88,y+56)], fill=(45,55,53), width=1)
        y += 96
    if s.get("footer"):
        card(d, 64,y+8, W-128,66, RED_, fa=10, ba=55)
        d.text((88,y+24), "⛔  "+s["footer"], font=F(20,"bold"), fill=(255,135,135))
    return img


def render_cta(d, img, s, accent, n, total):
    img = glow(img, W//2,H//2, accent, 700, 20)
    d = D(img)
    brand_bar(d, n, total, accent)
    emoji = s.get("emoji","💬")
    ew = d.textlength(emoji, font=F(90))
    d.text(((W-ew)//2, 180), emoji, font=F(90), fill=WHITE)
    cx_text(d, 326, s.get("headline",""),  F(54,"black"), WHITE)
    if s.get("headline2"):
        cx_text(d, 392, s["headline2"], F(54,"black"), WHITE)
    sub_y = 468 if s.get("headline2") else 418
    if s.get("subtext"):
        cx_text(d, sub_y,    s["subtext"],  F(25), (160,170,168))
    if s.get("subtext2"):
        cx_text(d, sub_y+40, s["subtext2"], F(25), (160,170,168))
    cta_text = s.get("cta_box","")
    if cta_text:
        cw_ = int(d.textlength(cta_text, font=F(24,"bold")))+80
        cx__ = (W-cw_)//2
        card(d, cx__,572, cw_,72, accent, fa=18, ba=80, radius=22)
        cx_text(d, 590, cta_text, F(24,"bold"), accent)
    divider(d, H-110)
    footer = s.get("footer","@tax.aii  •  AI-бухгалтер для РК  •  📌 Сохраните пост")
    cx_text(d, H-90, footer, F(20,"semibold"), (90,100,98))
    return img


RENDERERS = {
    "cover":      render_cover,
    "comparison": render_comparison,
    "list":       render_list,
    "table":      render_table,
    "checklist":  render_checklist,
    "banned":     render_banned,
    "cta":        render_cta,
}


def upload_image(path):
    for attempt in range(4):
        try:
            with open(path,"rb") as fh:
                r = requests.post("https://catbox.moe/user/api.php",
                    data={"reqtype":"fileupload"},
                    files={"fileToUpload":(path.name, fh,"image/jpeg")},
                    timeout=60)
            if r.status_code==200 and r.text.startswith("http"):
                return r.text.strip()
        except Exception as e:
            print(f"  upload attempt {attempt+1} failed: {e}")
            time.sleep(3)
    return None


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    config  = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    theme   = config.get("theme","teal")
    accent  = THEMES.get(theme, THEMES["teal"])
    slides  = config.get("slides",[])
    total   = len(slides)
    out_dir = Path(".")

    print(f"Rendering {total} slides (theme: {theme})")
    jpgs = []
    for i, slide_cfg in enumerate(slides, 1):
        stype    = slide_cfg.get("type","cover")
        renderer = RENDERERS.get(stype, render_cover)
        img = new_slide()
        img = renderer(D(img), img, slide_cfg, accent, i, total)
        out = out_dir / f"_slide_{i:02d}.jpg"
        img.save(str(out), "JPEG", quality=95)
        jpgs.append(out)
        print(f"  [{i}/{total}] {stype:12s} {out.name}  ({out.stat().st_size:,} bytes)")

    print("\nUploading...")
    urls = []
    for jpg in jpgs:
        url = upload_image(jpg)
        jpg.unlink()
        if url:
            urls.append(url)
            print(f"  OK {url}")
        else:
            print(f"  FAIL {jpg.name}")

    caption = config.get("caption","")
    if config.get("hashtags"):
        caption += "\n\n" + config["hashtags"]

    print(f"\n--- Caption ---\n{caption}\n")
    print("--- URLs ---")
    for u in urls:
        print(u)

    token   = os.environ.get("THREADS_ACCESS_TOKEN") or config.get("access_token","")
    user_id = os.environ.get("THREADS_USER_ID","26700305032981582")

    if token and len(urls) >= 2:
        print("\nPosting carousel to Threads...")
        base    = "https://graph.threads.net/v1.0"
        headers = {"Authorization": f"Bearer {token}"}
        ids = []
        for url in urls:
            r = requests.post(f"{base}/{user_id}/threads",
                params={"media_type":"IMAGE","image_url":url,"is_carousel_item":"true"},
                headers=headers, timeout=30)
            data = r.json()
            if "id" in data:
                ids.append(data["id"])
                time.sleep(1)
            else:
                print(f"  Container error: {data}")
        if len(ids) == len(urls):
            r = requests.post(f"{base}/{user_id}/threads",
                params={"media_type":"CAROUSEL","children":",".join(ids),"text":caption},
                headers=headers, timeout=30)
            carousel_id = r.json().get("id")
            time.sleep(2)
            if carousel_id:
                r = requests.post(f"{base}/{user_id}/threads_publish",
                    params={"creation_id":carousel_id}, headers=headers, timeout=30)
                media_id = r.json().get("id")
                if media_id:
                    print(f"POSTED! Media ID: {media_id}")
                else:
                    print(f"PUBLISH FAILED: {r.json()}")
    else:
        print("\n(Set THREADS_ACCESS_TOKEN env var to auto-post)")


if __name__ == "__main__":
    main()
