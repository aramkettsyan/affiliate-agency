#!/usr/bin/env python3
"""
Affiliate Agency - static site generator (v2, redesigned).

Builds a polished, trustworthy affiliate content site into ./public/ from
products.json + roundups.json + config.json. Every page includes:
  - a shared header (logo + nav) and footer (disclosure, links)
  - FTC affiliate disclosure
  - JSON-LD structured data (Review + FAQPage + Breadcrumb)
  - internal links (related products, roundups) for SEO
Also generates: homepage, per-product reviews, "best of" comparison pages,
an About page, sitemap.xml and robots.txt.

Article bodies come from content/<id>.html (hand-written). Run: python generate_site.py
"""

import json
import os
import re
import html
import subprocess
from datetime import date
from pathlib import Path

ROOT = Path(__file__).parent
PUBLIC = ROOT / "public"
YEAR = date.today().year
TODAY = date.today().isoformat()
TODAY_ISO = TODAY + "T00:00:00+00:00"  # full datetime+timezone; bare dates fail schema.org validation
DEFAULT_OG_IMAGE = "img/og-default.jpg"  # branded fallback so every page has a valid share/schema image
IMAGES = {}  # product id -> local image path (populated in main from images.json)


def _load_content_dates():
    """Map each content file to (first commit date, last commit date) from git history.

    Pages are rebuilt on every deploy, so build time says nothing about when a page really changed.
    The deploy workflow checks out with fetch-depth: 0 so this history is complete in CI.
    """
    try:
        out = subprocess.run(["git", "log", "--format=@%cs", "--name-only", "--", "content/"],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return {}
    dates, current = {}, None
    for line in out.splitlines():  # newest commit first
        if line.startswith("@"):
            current = line[1:]
        elif line.strip() and current:
            last = dates[line.strip()][1] if line.strip() in dates else current
            dates[line.strip()] = (current, last)
    return dates


CONTENT_DATES = _load_content_dates()


def content_dates(rel_path):
    """(first published, last modified) as YYYY-MM-DD; a file not yet committed counts as today."""
    return CONTENT_DATES.get(rel_path, (TODAY, TODAY))


def month_label(iso_date):
    return date.fromisoformat(iso_date).strftime("%B %Y")


def image_for(product):
    return IMAGES.get(product["id"])


def iso_dt(d):
    """Turn a stored 'YYYY-MM-DD' (or already-ISO) date into a full ISO-8601
    datetime with timezone, which schema.org's date validators require."""
    d = str(d)
    return d if "T" in d else d + "T00:00:00+00:00"


def abs_url(config, path):
    return f"{config['base_url'].rstrip('/')}/{path.lstrip('/')}"


def image_url_for(product, config):
    """Absolute image URL for a product: its own fetched image if we have
    one, otherwise the site's branded default so the field is never empty."""
    img = image_for(product)
    return abs_url(config, img) if img else abs_url(config, DEFAULT_OG_IMAGE)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def slugify(text):
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text or "page"


def load_json(name):
    with open(ROOT / name, encoding="utf-8") as f:
        return json.load(f)


def e(text):
    return html.escape(str(text))


# Map a product to an emoji + accent colour based on its niche/category.
ICONS = [
    ("dog", "🐕", "#b45309"), ("puppy", "🐕", "#b45309"), ("terrier", "🐕", "#b45309"),
    ("cat", "🐱", "#7c3aed"), ("feline", "🐱", "#7c3aed"),
    ("reptile", "🦎", "#15803d"), ("chameleon", "🦎", "#15803d"), ("gecko", "🦎", "#15803d"),
    ("wood", "🔨", "#92400e"), ("shed", "🔨", "#92400e"), ("shop", "🔨", "#92400e"),
    ("boat", "⛵", "#0369a1"), ("cnc", "🔧", "#92400e"), ("saw", "🔧", "#92400e"),
    ("sewing", "✂️", "#be185d"), ("rail", "🚂", "#0f766e"), ("declutter", "📦", "#0d9488"),
    ("organization", "📦", "#0d9488"),
    ("aquaponics", "🌱", "#16a34a"), ("garden", "🌱", "#16a34a"), ("backyard", "🌱", "#16a34a"),
    ("tiny house", "🏠", "#a16207"), ("container", "🏠", "#a16207"), ("home", "🏠", "#a16207"),
    ("survival", "⛺", "#166534"), ("water", "💧", "#0284c7"), ("energy", "⚡", "#ca8a04"),
    ("astrology", "🔮", "#7c3aed"), ("moon", "🌙", "#6d28d9"), ("soulmate", "❤️", "#db2777"),
    ("manifest", "✨", "#7c3aed"), ("genius", "✨", "#7c3aed"), ("wealth", "💰", "#15803d"),
    ("dental", "🦷", "#0891b2"), ("joint", "🦴", "#b45309"), ("blood sugar", "💉", "#dc2626"),
    ("hearing", "👂", "#0d9488"), ("prostate", "💊", "#0e7490"), ("men's", "💊", "#0e7490"),
    ("supplement", "💊", "#0891b2"), ("productivity", "⏰", "#2563eb"), ("fitness", "💪", "#dc2626"),
]


def _optional_json(name, default):
    return load_json(name) if (ROOT / name).exists() else default


VIS = _optional_json("visibility.json", {})          # which pages stay out of Google, and duplicate canonicals
TOPICS = _optional_json("topics.json", [])           # woodworking/DIY hub sections (the site's main subject)
HIDDEN = set(VIS.get("noindex_products", []))
HIDDEN_ROUNDUPS = set(VIS.get("noindex_roundups", []))
HIDDEN_GUIDES = set(VIS.get("noindex_guides", []))
CANONICAL_TO = VIS.get("canonical_to", {})


def icon_for(product):
    hay = f"{product.get('niche','')} {product.get('category','')} {product.get('name','')}".lower()
    for key, emoji, color in ICONS:
        if key in hay:
            return emoji, color
    return "⭐", "#2563eb"


# ---------------------------------------------------------------------------
# Article body (hand-written content preferred)
# ---------------------------------------------------------------------------

def custom_article(product):
    path = ROOT / "content" / f"{product['id']}.html"
    return path.read_text(encoding="utf-8") if path.exists() else None


def ai_article(product, config):
    try:
        import anthropic
    except ImportError:
        return None
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    client = anthropic.Anthropic()
    prompt = (
        f"Write a balanced, honest 700-word product review in clean HTML (h2/p/ul/li only) "
        f"for {product['name']} ({product.get('category','')}). Best for {product.get('best_for','')}. "
        f"Summary: {product.get('summary','')}. Be genuinely useful, no invented facts, no fake guarantees. "
        f"Do not include the affiliate link."
    )
    msg = client.messages.create(model=config.get("llm_model", "claude-opus-4-8"),
                                 max_tokens=1800, messages=[{"role": "user", "content": prompt}])
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


def template_article(product):
    pros = "".join(f"<li>{e(p)}</li>" for p in product.get("pros", []))
    cons = "".join(f"<li>{e(c)}</li>" for c in product.get("cons", []))
    return (f"<p>{e(product.get('summary',''))}</p>"
            f"<h2>Who is it for?</h2><p>Best for {e(product.get('best_for',''))}.</p>"
            + (f"<h2>The good</h2><ul>{pros}</ul>" if pros else "")
            + (f"<h2>Things to keep in mind</h2><ul>{cons}</ul>" if cons else ""))


# Old template closing line, which endorsed products nobody here has used. Rewritten at build time so
# hundreds of content files don't get a false "updated today" date.
_TEMPLATE_VERDICT = re.compile(
    r"is a solid option in the (.*?) space for the right person\."
    r"(?: Because it's sold through ClickBank,\s*it's backed by a 60-day money-back guarantee, so trying it is low-risk\.)?", re.S)


def article_body(product, config):
    return _TEMPLATE_VERDICT.sub(
        "may be worth a look if it matches what you need, but we haven't used it ourselves, so this page is a "
        "summary of public information and not a hands-on test. ClickBank handles the order and refunds.",
        _article_body(product, config))


def _article_body(product, config):
    return (custom_article(product)
            or (ai_article(product, config) if config.get("use_llm") else None)
            or template_article(product))


# ---------------------------------------------------------------------------
# FAQs (honest, derived from product data) -> useful content + FAQ rich results
# ---------------------------------------------------------------------------

def faqs_for(product):
    name = product["name"]
    price = product.get("price", "")
    faqs = []
    faqs.append((f"Is {name} legit?",
                 f"{name} is sold through ClickBank, an established online retailer that handles the payment "
                 f"and refund requests. That covers the order itself. It doesn't prove the vendor's marketing "
                 f"claims, so check what is included on the order page and note the refund deadline."))
    # "guarantee" in products.json overrides the ClickBank default when the seller states different terms
    if product.get("guarantee"):
        faqs.append((f"Does {name} have a money-back guarantee?",
                     f"{product['guarantee']}. Confirm the refund period on the order page before you pay."))
    else:
        faqs.append((f"Does {name} have a money-back guarantee?",
                 f"Yes. Because {name} is sold via ClickBank, it comes with ClickBank's standard "
                 f"60-day money-back guarantee, so you can request a refund within 60 days if it "
                 f"isn't right for you."))
    if product.get("best_for"):
        faqs.append((f"Who is {name} best for?",
                     f"{name} is best for {product['best_for']}."))
    if price:
        faqs.append((f"How much does {name} cost?",
                     f"Pricing is {price}. Vendors often run discounts, so check the current price "
                     f"on the official page before buying."))
    return faqs


def faq_html(faqs):
    if not faqs:
        return ""
    items = "".join(
        f'<div class="faq"><h3>{e(q)}</h3><p>{e(a)}</p></div>' for q, a in faqs)
    return f'<section class="faqs"><h2>Frequently asked questions</h2>{items}</section>'


def faq_schema(faqs):
    if not faqs:
        return None
    return {
        "@context": "https://schema.org", "@type": "FAQPage",
        "mainEntity": [
            {"@type": "Question", "name": q,
             "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs],
    }


# ---------------------------------------------------------------------------
# Shared chrome: header, footer, page shell
# ---------------------------------------------------------------------------

STYLE = """
:root{
  --bg:#ffffff;--ink:#16202c;--muted:#5b6b7b;--line:#e6ebf1;--soft:#f6f8fb;
  --brand:#1d4ed8;--brand-d:#1e3a8a;--accent:#0ea5a4;--warn:#fff7e6;--warn-b:#ffe1a8;
  --radius:14px;--shadow:0 1px 2px rgba(16,32,44,.04),0 8px 24px rgba(16,32,44,.06);
}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  color:var(--ink);background:var(--bg);line-height:1.65;font-size:17px}
a{color:var(--brand);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:920px;margin:0 auto;padding:0 20px}
header.site{position:sticky;top:0;z-index:20;background:rgba(255,255,255,.92);backdrop-filter:saturate(1.2) blur(8px);
  border-bottom:1px solid var(--line)}
header.site .row{display:flex;align-items:center;justify-content:space-between;height:62px}
.logo{display:flex;align-items:center;gap:10px;font-weight:800;font-size:19px;color:var(--ink)}
.logo:hover{text-decoration:none}
.logo .mark{width:30px;height:30px;border-radius:8px;background:linear-gradient(135deg,var(--brand),var(--accent));
  display:grid;place-items:center;color:#fff;font-size:16px;font-weight:800}
nav.main{display:flex;gap:18px;font-size:15px;font-weight:600}
nav.main a{color:var(--muted)}nav.main a:hover{color:var(--ink);text-decoration:none}
@media(max-width:640px){header.site{position:static}header.site .row{flex-direction:column;align-items:flex-start;height:auto;padding-top:10px;padding-bottom:10px;gap:8px}
  nav.main{gap:8px 14px;font-size:14px;flex-wrap:wrap}.logo{font-size:17px}
  table.cmp,article table{display:block;overflow-x:auto}}
.hero{background:linear-gradient(180deg,var(--soft),#fff);border-bottom:1px solid var(--line);padding:54px 0 40px}
.hero h1{font-size:40px;line-height:1.12;margin:0 0 12px;letter-spacing:-.02em}
.hero p{font-size:19px;color:var(--muted);margin:0;max-width:640px}
@media(max-width:640px){.hero h1{font-size:30px}.hero p{font-size:17px}}
.disclosure{background:var(--warn);border:1px solid var(--warn-b);padding:11px 15px;border-radius:10px;
  font-size:13.5px;color:#6b4e16;margin:18px 0}
h1{font-size:32px;line-height:1.18;letter-spacing:-.02em;margin:.2em 0 .4em}
h2{font-size:23px;margin:1.7em 0 .5em;letter-spacing:-.01em}
h3{font-size:18px;margin:1.2em 0 .3em}
.section-title{display:flex;align-items:baseline;justify-content:space-between;margin-top:36px}
.section-title a{font-size:14px;font-weight:600}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin:18px 0}
@media(max-width:640px){.grid{grid-template-columns:1fr}}
.card{border:1px solid var(--line);border-radius:var(--radius);padding:18px;background:#fff;box-shadow:var(--shadow);
  transition:transform .12s ease,box-shadow .12s ease;display:flex;flex-direction:column}
.card:hover{transform:translateY(-2px);box-shadow:0 6px 14px rgba(16,32,44,.10)}
.card .ic{width:42px;height:42px;border-radius:10px;display:grid;place-items:center;font-size:22px;color:#fff;margin-bottom:10px}
.card .thumb{width:100%;height:160px;object-fit:contain;background:#f6f8fb;border:1px solid var(--line);
  border-radius:10px;margin-bottom:12px;padding:6px}
.hero-img{width:100%;max-height:340px;object-fit:contain;background:var(--soft);border:1px solid var(--line);
  border-radius:var(--radius);padding:10px;margin:8px 0 4px}
.card h3{margin:.1em 0 .35em;font-size:18px}.card h3 a{color:var(--ink)}
.card p{margin:0 0 12px;color:var(--muted);font-size:15px;flex:1}
.meta{font-size:12.5px;color:var(--muted);display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px}
.badge{background:var(--soft);border:1px solid var(--line);border-radius:999px;padding:2px 9px;font-weight:600}
.btn{display:inline-block;background:var(--brand);color:#fff;font-weight:700;padding:11px 18px;border-radius:10px;
  text-align:center}.btn:hover{background:var(--brand-d);text-decoration:none}
.btn.ghost{background:#fff;color:var(--brand);border:1.5px solid var(--brand)}
.btn.block{display:block}
.crumb{font-size:13px;color:var(--muted);margin:18px 0 4px}.crumb a{color:var(--muted)}
.verdict{background:var(--soft);border:1px solid var(--line);border-left:4px solid var(--accent);
  border-radius:10px;padding:14px 16px;margin:16px 0}
.verdict strong{display:block;margin-bottom:4px}
.cta-box{background:linear-gradient(135deg,#f0f7ff,#eefcfb);border:1px solid var(--line);border-radius:var(--radius);
  padding:20px;margin:22px 0;text-align:center}
.cta-box .price{font-size:13px;color:var(--muted);margin-top:8px}
article p,article ul,article ol{font-size:17px}article li{margin:.2em 0}
.faqs{margin-top:30px;border-top:1px solid var(--line);padding-top:8px}
.faq{padding:14px 0;border-bottom:1px solid var(--line)}.faq h3{margin:0 0 4px}.faq p{margin:0;color:var(--muted)}
.related{margin-top:34px}
.byline{font-size:13.5px;color:var(--muted);margin:6px 0 0;display:flex;align-items:center;gap:8px}
.byline .av{width:26px;height:26px;border-radius:50%;background:linear-gradient(135deg,var(--brand),var(--accent));
  display:inline-grid;place-items:center;color:#fff;font-size:12px;font-weight:700}
footer.site{margin-top:56px;border-top:1px solid var(--line);background:var(--soft)}
footer.site .row{display:grid;grid-template-columns:1.4fr 1fr;gap:24px;padding:30px 0}
@media(max-width:640px){footer.site .row{grid-template-columns:1fr}}
footer.site h4{margin:0 0 8px;font-size:14px}
footer.site a{color:var(--muted);display:block;font-size:14px;margin:3px 0}
footer .fine{font-size:12.5px;color:var(--muted);border-top:1px solid var(--line);padding:14px 0}
table.cmp,article table{width:100%;border-collapse:collapse;margin:16px 0;font-size:15px}
table.cmp th,table.cmp td,article th,article td{border:1px solid var(--line);padding:9px 11px;text-align:left}
table.cmp th,article th{background:var(--soft)}
"""


def header_html(config):
    name = e(config["site_name"])
    return f"""<header class="site"><div class="wrap row">
<a class="logo" href="index.html"><span class="mark">HB</span>{name}</a>
<nav class="main">
<a href="woodworking.html">Woodworking</a>
<a href="guides.html">Guides</a>
<a href="best-guides.html">Comparisons</a>
<a href="all-reviews.html">Reviews</a>
<a href="about.html">About</a>
</nav></div></header>"""


def footer_html(config, roundups):
    name = e(config["site_name"])
    links = "".join(f'<a href="{r["id"]}.html">{e(r["title"].split(" (")[0])}</a>' for r in roundups[:5] if r["id"] not in HIDDEN_ROUNDUPS)
    return f"""<footer class="site"><div class="wrap">
<div class="row">
<div><h4>{name}</h4>
<p style="color:var(--muted);font-size:14px;margin:0">{e(config['site_tagline'])}. Most reviews are
based on public information, not hands-on testing, and we say what we couldn't confirm.</p></div>
<div><h4>Popular guides</h4>{links}<a href="about.html">About &amp; how we review</a></div>
</div>
<div class="fine">{e(config['affiliate_disclosure'])}<br>&copy; {YEAR} {name}. Information is for general
guidance and may change &mdash; always verify details on the official product page before buying.</div>
</div></footer>"""


def analytics_head(config):
    """Google Analytics 4 tag + automatic affiliate-click event tracking.
    Active only when config['ga_measurement_id'] (e.g. 'G-XXXXXXXXXX') is set.

    GA4 already auto-excludes the classic IAB/ABC known-bots list server-side.
    This adds a client-side guard for what that list misses: headless/automation
    browsers (navigator.webdriver, set by Selenium/Puppeteer/Playwright) and
    self-identifying crawler user agents (AI bots, SEO bots, uptime monitors).
    Matched bots never trigger the gtag.js load, so they send zero hits to GA."""
    gid = (config.get("ga_measurement_id") or "").strip()
    if not gid:
        return ""
    tmpl = '''<script>
(function(){
var ua=navigator.userAgent||'';
var botRe=/bot|crawl|spider|slurp|headless|phantom|selenium|puppeteer|playwright|python-requests|python-urllib|java\\/|libwww|curl|wget|scrapy|httpclient|okhttp|axios|node-fetch|ahrefsbot|semrushbot|mj12bot|dotbot|petalbot|bytespider|gptbot|oai-searchbot|ccbot|claudebot|anthropic|perplexitybot|applebot|bingpreview|facebookexternalhit|linkedinbot|discordbot|telegrambot|whatsapp|slackbot|pingdom|uptimerobot|site24x7|lighthouse|pagespeed|gtmetrix/i;
if(navigator.webdriver||botRe.test(ua)){return;}
var s=document.createElement('script');
s.async=true;s.src='https://www.googletagmanager.com/gtag/js?id=GID';
document.head.appendChild(s);
window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}
window.gtag=gtag;
gtag('js',new Date());gtag('config','GID');
document.addEventListener('click',function(ev){
  var a=ev.target.closest&&ev.target.closest('a[rel*="sponsored"]');
  if(a){gtag('event','affiliate_click',{link_url:a.href,link_text:(a.textContent||'').trim().substring(0,80),page_path:location.pathname});}
},true);
})();
</script>'''
    return tmpl.replace("GID", gid)


def page_shell(config, roundups, *, title, description, canonical, body,
               og_type="article", schema_objs=None, image=None, noindex=False):
    schema = ""
    for obj in (schema_objs or []):
        if obj:
            schema += f'<script type="application/ld+json">{json.dumps(obj)}</script>'
    analytics = analytics_head(config)
    img_url = image or abs_url(config, DEFAULT_OG_IMAGE)
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">
<link rel="canonical" href="{e(canonical)}">
<meta name="robots" content="{"noindex, follow" if noindex else "index, follow"}">
<meta property="og:type" content="{og_type}"><meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(description)}"><meta property="og:url" content="{e(canonical)}">
<meta property="og:site_name" content="{e(config['site_name'])}">
<meta property="og:image" content="{e(img_url)}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{e(img_url)}">
{analytics}
{schema}<style>{STYLE}</style></head>
<body>{header_html(config)}
<main class="wrap">{body}</main>
{footer_html(config, roundups)}</body></html>"""


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------

def product_card(product):
    emoji, color = icon_for(product)
    slug = slugify(product["name"])
    cat = e(product.get("category", ""))
    img = image_for(product)
    visual = (f'<img class="thumb" src="{e(img)}" alt="{e(product["name"])} product image" loading="lazy">'
              if img else "")
    return (f'<div class="card">{visual}'
            f'<h3><a href="{slug}.html">{e(product["name"])}</a></h3>'
            f'<div class="meta"><span class="badge">{cat}</span></div>'
            f'<p>{e(product.get("summary",""))}</p>'
            f'<a class="btn ghost block" href="{slug}.html">Read review</a></div>')


def cta_button(product, label=None):
    label = label or f'Visit the official {product["name"]} page →'
    price = product.get("price", "")
    price_html = f'<div class="price">Pricing: {e(price)} · {e(product.get("guarantee", "60-day money-back guarantee via ClickBank"))}</div>' if price else ""
    return (f'<div class="cta-box"><a class="btn" href="{e(product["affiliate_url"])}" '
            f'rel="nofollow sponsored" target="_blank">{e(label)}</a>{price_html}</div>')


GUIDES_ALL = []
ALL_PRODUCTS = []


def render_article(product, config, roundups, related):
    slug = slugify(product["name"])
    page_slug = slug if product["id"] in HIDDEN else CANONICAL_TO.get(slug, slug)
    canonical = f"{config['base_url'].rstrip('/')}/{page_slug}.html"
    first_date, last_date = content_dates(f"content/{product['id']}.html")
    emoji, color = icon_for(product)
    body_inner = article_body(product, config)
    faqs = faqs_for(product)

    crumb = (f'<div class="crumb"><a href="index.html">Home</a> › '
             f'<a href="all-reviews.html">Reviews</a> › {e(product["name"])}</div>')
    head = (f'<div class="ic" style="background:{color};width:48px;height:48px;font-size:26px;border-radius:12px">{emoji}</div>'
            if False else "")
    verdict = (f'<div class="verdict"><strong>Quick verdict</strong>'
               f'{e(product.get("summary",""))} Best for {e(product.get("best_for","the right buyer"))}. '
               f'Sold through ClickBank, which handles refunds.</div>')
    byline = ('<div class="byline"><span class="av">HB</span> By Honest Buy Reviews, from public information · '
              f'Updated {month_label(last_date)}</div>')

    img = image_for(product)
    hero_img = (f'<img class="hero-img" src="{e(img)}" alt="{e(product["name"])} product image">'
                if img else "")

    rel_html = ""
    if related:
        rel_html = ('<div class="related"><div class="section-title"><h2>Related reviews</h2></div>'
                    '<div class="grid">' + "".join(product_card(r) for r in related) + '</div></div>')

    _bid = {p_["id"]: p_ for p_ in ALL_PRODUCTS}
    rg = [g for g in GUIDES_ALL if g.get("related_product_id") == product["id"]
          or (g.get("related_product_id") in _bid and slugify(_bid[g["related_product_id"]]["name"]) == slugify(product["name"]))
          or product["id"] in g.get("also_link_from", [])]
    if product["id"] not in HIDDEN:
        rg = [g for g in rg if g["id"] not in HIDDEN_GUIDES]
    if rg:
        rel_html += ('<div class="related"><div class="section-title"><h2>Related guides</h2></div><ul>'
                     + "".join(f'<li><a href="{e(g["id"])}.html">{e(g["title"])}</a></li>' for g in rg) + '</ul></div>')

    disclosure = f'<div class="disclosure">{e(config["affiliate_disclosure"])}</div>'
    body = (crumb + f'<h1>{e(product["name"])} Review ({YEAR})</h1>' + byline + hero_img + disclosure + verdict
            + cta_button(product) + f'<article>{body_inner}</article>' + cta_button(product)
            + faq_html(faqs) + rel_html)

    img_url = image_url_for(product, config)
    org = {"@type": "Organization", "name": config["site_name"], "url": config["base_url"]}
    # Product must be the top-level type with "review" nested inside it (not the
    # reverse) — Google's Product-snippets validator requires the Product entity
    # itself to carry offers/review/aggregateRating directly. We skip offers
    # (no reliable live price data for ClickBank vendor pages) and skip
    # aggregateRating (no genuine per-product rating data — fabricating one
    # would violate Google's review-snippet policy), so "review" is what
    # makes the Product eligible.
    product_schema = {
        "@context": "https://schema.org", "@type": "Product",
        "name": product["name"], "category": product.get("category", ""),
        "description": product.get("summary", ""), "image": img_url, "url": canonical,
        "review": {
            "@type": "Review", "author": org, "publisher": org,
            "reviewBody": product.get("summary", ""),
            "datePublished": iso_dt(first_date), "dateModified": iso_dt(last_date), "url": canonical,
        },
    }
    crumb_schema = {
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": config["base_url"]},
            {"@type": "ListItem", "position": 2, "name": product["name"], "item": canonical}],
    }
    title = f'{product["name"]} Review ({YEAR}): Worth It? | {config["site_name"]}'
    return slug, page_shell(config, roundups, title=title,
                            description=product.get("summary", "")[:155], canonical=canonical,
                            body=body, schema_objs=[product_schema, faq_schema(faqs), crumb_schema],
                            image=img_url, noindex=product["id"] in HIDDEN)


def render_roundup(roundup, by_id, config, roundups):
    items = [by_id[p] for p in roundup["product_ids"]
             if p in by_id and (p not in HIDDEN or roundup["id"] in HIDDEN_ROUNDUPS)]
    canonical = f"{config['base_url'].rstrip('/')}/{roundup['id']}.html"
    crumb = (f'<div class="crumb"><a href="index.html">Home</a> › '
             f'<a href="best-guides.html">Best Guides</a> › {e(roundup["title"].split(" (")[0])}</div>')
    rows = ""
    for i, p in enumerate(items, 1):
        emoji, color = icon_for(p)
        slug = slugify(p["name"])
        rows += (f'<tr><td><strong>{i}. {e(p["name"])}</strong></td>'
                 f'<td>{e(p.get("best_for",""))}</td>'
                 f'<td><a href="{slug}.html">Read review</a></td></tr>')
    table = (f'<table class="cmp"><tr><th>Product</th><th>Best for</th><th></th></tr>{rows}</table>')

    blocks = ""
    for i, p in enumerate(items, 1):
        emoji, color = icon_for(p)
        slug = slugify(p["name"])
        img = image_for(p)
        visual = (f'<img class="thumb" src="{e(img)}" alt="{e(p["name"])} product image" loading="lazy">'
                  if img else f'<div class="ic" style="background:{color}">{emoji}</div>')
        blocks += (f'<div class="card" style="margin:16px 0">'
                   f'{visual}'
                   f'<h2 style="margin:.2em 0">{i}. {e(p["name"])}</h2>'
                   f'<p style="color:var(--muted)">{e(p.get("summary",""))}</p>'
                   f'<p style="font-size:14px"><strong>Best for:</strong> {e(p.get("best_for",""))}</p>'
                   f'<div style="display:flex;gap:10px;flex-wrap:wrap">'
                   f'<a class="btn ghost" href="{slug}.html">Full review</a>'
                   f'<a class="btn" href="{e(p["affiliate_url"])}" rel="nofollow sponsored" target="_blank">Official site →</a>'
                   f'</div></div>')

    disclosure = f'<div class="disclosure">{e(config["affiliate_disclosure"])}</div>'
    byline = ('<div class="byline"><span class="av">HB</span> By the Honest Buy Reviews editorial team · '
              f'Updated {date.today().strftime("%B %Y")}</div>')
    # hand-written comparison text, if this roundup has any
    extra = ROOT / "content" / "roundups" / f"{roundup['id']}.html"
    extra_html = f'<article>{extra.read_text(encoding="utf-8")}</article>' if extra.exists() else ""
    body = (crumb + f'<h1>{e(roundup["title"])}</h1>' + byline + disclosure
            + f'<p style="font-size:19px;color:var(--muted)">{e(roundup["intro"])}</p>' + extra_html
            + '<h2>At a glance</h2>' + table + '<h2>The picks, reviewed</h2>' + blocks)

    crumb_schema = {
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": config["base_url"]},
            {"@type": "ListItem", "position": 2, "name": roundup["title"], "item": canonical}],
    }
    list_schema = {
        "@context": "https://schema.org", "@type": "ItemList",
        "itemListElement": [{"@type": "ListItem", "position": i, "name": p["name"]}
                            for i, p in enumerate(items, 1)],
    }
    title = f'{roundup["title"]} | {config["site_name"]}'
    return page_shell(config, roundups, title=title, description=roundup["intro"][:155],
                      canonical=canonical, body=body, schema_objs=[crumb_schema, list_schema],
                      noindex=roundup["id"] in HIDDEN_ROUNDUPS)


def render_best_guides(roundups, config):
    canonical = f"{config['base_url'].rstrip('/')}/best-guides.html"
    cards = ""
    for r in roundups:
        if r["id"] in HIDDEN_ROUNDUPS:
            continue
        cards += (f'<div class="card"><h3><a href="{r["id"]}.html">{e(r["title"])}</a></h3>'
                  f'<p>{e(r["intro"])}</p>'
                  f'<a class="btn ghost block" href="{r["id"]}.html">Read guide</a></div>')
    body = ('<div class="crumb"><a href="index.html">Home</a> › Best Guides</div>'
            '<h1>Best Guides &amp; Comparisons</h1>'
            '<p style="font-size:19px;color:var(--muted)">Side-by-side comparisons of the most popular '
            'products in each niche, so you can pick the right one fast.</p>'
            f'<div class="grid">{cards}</div>')
    return page_shell(config, roundups, title=f'Best Guides &amp; Comparisons | {config["site_name"]}',
                      description="Honest side-by-side comparisons of the most popular products in each niche.",
                      canonical=canonical, body=body, og_type="website")


def guide_body(guide):
    path = ROOT / "content" / "guides" / f"{guide['id']}.html"
    return path.read_text(encoding="utf-8") if path.exists() else f"<p>{e(guide.get('summary',''))}</p>"


def render_guide(guide, config, roundups, by_id):
    gid = guide["id"]
    last_date = max(content_dates(f"content/guides/{gid}.html")[1], guide.get("date", TODAY))
    canonical = f"{config['base_url'].rstrip('/')}/{gid}.html"
    crumb = (f'<div class="crumb"><a href="index.html">Home</a> › '
             f'<a href="guides.html">Guides</a> › {e(guide["title"])}</div>')
    byline = ('<div class="byline"><span class="av">HB</span> By the Honest Buy Reviews editorial team · '
              f'Updated {month_label(last_date)}</div>')
    disclosure = f'<div class="disclosure">{e(config["affiliate_disclosure"])}</div>'

    # soft recommendation CTA to the related product
    rec = ""
    rp = by_id.get(guide.get("related_product_id"))
    if rp and guide.get("review_link_only"):
        # product we couldn't verify: point to the review, not straight to the seller
        rec = (f'<div class="cta-box"><strong>{e(guide.get("review_link_text", "Looking at coop or project plans?"))}</strong> Read what we could and '
               f'couldn\'t confirm first.<br><a class="btn ghost" href="{slugify(rp["name"])}.html">'
               f'{e(rp["name"])} review</a></div>')
    elif rp:
        rslug = slugify(rp["name"])
        rec = (f'<div class="cta-box"><strong>Related product (we haven\'t tested it):</strong> '
               f'{e(rp["name"])}<br><a class="btn" href="{e(rp["affiliate_url"])}" rel="nofollow sponsored" '
               f'target="_blank">Check {e(rp["name"])} →</a> &nbsp; '
               f'<a class="btn ghost" href="{rslug}.html">Read our full review</a></div>')

    faqs = [(f["q"], f["a"]) for f in guide.get("faqs", [])]
    # optional "also_link_from" on a guide cross-links it with guides/reviews on the same topic that
    # recommend a different product; those links come first so the [:4] cap can't drop them.
    linked = [g for g in GUIDES_ALL if g["id"] != gid
              and (gid in g.get("also_link_from", []) or g["id"] in guide.get("also_link_from", []))]
    same_product = [g for g in GUIDES_ALL if g["id"] != gid and g not in linked
                    and g.get("related_product_id") == guide.get("related_product_id")]
    others = [g for g in linked[::-1] + same_product[::-1]
              if g["id"] not in HIDDEN_GUIDES or gid in HIDDEN_GUIDES][:4]
    more = ""
    if others:
        more = ('<div class="related"><div class="section-title"><h2>More guides on this topic</h2></div><ul>'
                + "".join(f'<li><a href="{e(g["id"])}.html">{e(g["title"])}</a></li>' for g in others) + '</ul></div>')
    body = (crumb + f'<h1>{e(guide["title"])}</h1>' + byline + disclosure
            + f'<article>{guide_body(guide)}</article>' + rec + faq_html(faqs) + more)

    guide_img = abs_url(config, DEFAULT_OG_IMAGE)
    article_schema = {
        "@context": "https://schema.org", "@type": "Article",
        "headline": guide["title"], "description": guide.get("summary", ""), "image": guide_img,
        "author": {"@type": "Organization", "name": config["site_name"], "url": config["base_url"]},
        "publisher": {"@type": "Organization", "name": config["site_name"], "url": config["base_url"]},
        "datePublished": iso_dt(guide.get("date", TODAY)), "dateModified": iso_dt(last_date), "url": canonical,
    }
    crumb_schema = {
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": config["base_url"]},
            {"@type": "ListItem", "position": 2, "name": "Guides",
             "item": f"{config['base_url'].rstrip('/')}/guides.html"},
            {"@type": "ListItem", "position": 3, "name": guide["title"], "item": canonical}],
    }
    title = f'{guide["title"]} | {config["site_name"]}'
    return gid, page_shell(config, roundups, title=title, description=guide.get("summary", "")[:155],
                           canonical=canonical, body=body,
                           schema_objs=[article_schema, faq_schema(faqs), crumb_schema],
                           image=guide_img, noindex=gid in HIDDEN_GUIDES)


def guide_card(g):
    return (f'<div class="card"><h3><a href="{g["id"]}.html">{e(g["title"])}</a></h3>'
            f'<p>{e(g.get("summary",""))}</p>'
            f'<a class="btn ghost block" href="{g["id"]}.html">Read guide</a></div>')


def topic_sections(guides):
    by = {g["id"]: g for g in guides}
    return "".join(f'<div class="section-title"><h2>{e(tp["title"])}</h2></div><div class="grid">'
                   + "".join(guide_card(by[i]) for i in tp["guides"] if i in by) + '</div>' for tp in TOPICS)


def render_woodworking(config, roundups, guides, by_id):
    """Hub page for the site's main subject."""
    canonical = f"{config['base_url'].rstrip('/')}/woodworking.html"
    plan_ids = next((r["product_ids"] for r in roundups if r["id"] == "best-woodworking-plans"), [])
    plans = "".join(product_card(by_id[i]) for i in plan_ids if i in by_id)
    body = ('<div class="crumb"><a href="index.html">Home</a> › Woodworking</div>'
            '<h1>Woodworking and DIY Guides</h1>'
            '<p style="font-size:19px;color:var(--muted)">Start with the problem in front of you: a cracked top, '
            'a gap in a joint, a damp shed or a garage too cold to glue in. Each guide covers the likely cause, '
            'what to check first and how to fix it.</p>' + topic_sections(guides)
            + '<div class="section-title"><h2>Thinking of buying plans?</h2>'
            '<a href="best-woodworking-plans.html">See the comparison →</a></div>'
            f'<div class="grid">{plans}</div>')
    return page_shell(config, roundups, title=f'Woodworking and DIY Guides | {config["site_name"]}',
                      description="Fix cracks, warping, joint gaps and blotchy stain, set up a small workshop, and plan sheds and outdoor builds.",
                      canonical=canonical, body=body, og_type="website")


def render_all_reviews(products, config, roundups):
    """Plain list of every review, so the homepage doesn't have to carry hundreds of product cards."""
    canonical = f"{config['base_url'].rstrip('/')}/all-reviews.html"

    def listing(items):
        seen = {slugify(p["name"]): p["name"] for p in items}
        return "<ul>" + "".join(f'<li><a href="{s}.html">{e(n)}</a></li>'
                                for s, n in sorted(seen.items(), key=lambda x: x[1].lower())) + "</ul>"
    cats = {}
    for p in products:
        if p["id"] not in HIDDEN and slugify(p["name"]) not in CANONICAL_TO:
            cats.setdefault(p.get("category", "Other"), []).append(p)
    body = ('<div class="crumb"><a href="index.html">Home</a> › Reviews</div><h1>All Reviews</h1>'
            '<p style="font-size:19px;color:var(--muted)">Our fuller reviews, by category. Most are '
            'summaries of public information, not hands-on tests.</p><article>'
            + "".join(f'<h2>{e(c)}</h2>{listing(i)}' for c, i in sorted(cats.items(), key=lambda x: -len(x[1])))
            + '<p><a href="archive.html">Older short summaries and off-topic pages →</a></p></article>')
    return page_shell(config, roundups, title=f'All Reviews | {config["site_name"]}',
                      description="Reviews of woodworking plans and home, garden and pet guides, listed by category.",
                      canonical=canonical, body=body, og_type="website")


def render_archive(products, guides, config, roundups):
    """Everything kept live but out of search, so readers with old links can still find it."""
    canonical = f"{config['base_url'].rstrip('/')}/archive.html"
    seen = {slugify(p["name"]): p["name"] for p in products if p["id"] in HIDDEN}
    items = sorted(seen.items(), key=lambda x: x[1].lower())
    old = [(g["id"], g["title"]) for g in guides if g["id"] in HIDDEN_GUIDES]

    def listing(rows):
        return "<ul>" + "".join(f'<li><a href="{s}.html">{e(n)}</a></li>' for s, n in rows) + "</ul>"
    body = ('<div class="crumb"><a href="index.html">Home</a> › <a href="all-reviews.html">Reviews</a> › Archive</div>'
            '<h1>Archive</h1><p style="font-size:19px;color:var(--muted)">Short product summaries and older articles '
            'outside our main subjects. We no longer update most of these. Treat readings as entertainment, be very '
            'skeptical of any device said to make free energy, and see a professional about health questions.</p>'
            f'<article><h2>Product summaries</h2>{listing(items)}<h2>Older articles</h2>{listing(old)}</article>')
    return page_shell(config, roundups, title=f'Archive | {config["site_name"]}',
                      description="Older short summaries and off-topic articles.",
                      canonical=canonical, body=body, og_type="website", noindex=True)


def render_guides_index(guides, config, roundups):
    canonical = f"{config['base_url'].rstrip('/')}/guides.html"
    in_topics = {gid for tp in TOPICS for gid in tp["guides"]}
    rest = [g for g in reversed(guides) if g["id"] not in in_topics and g["id"] not in HIDDEN_GUIDES]
    cards = "".join(guide_card(g) for g in rest)
    body = ('<div class="crumb"><a href="index.html">Home</a> › Guides</div>'
            '<h1>Guides &amp; How-Tos</h1>'
            '<p style="font-size:19px;color:var(--muted)">Practical, plain-English answers to the questions '
            'people actually ask &mdash; with links to related products where they help.</p>'
            + topic_sections(guides)
            + '<div class="section-title"><h2>Other how-to guides</h2></div>'
            + (f'<div class="grid">{cards}</div>' if cards else
               '<p style="color:var(--muted)">New guides are published regularly. Check back soon.</p>'))
    return page_shell(config, roundups, title=f'Guides &amp; How-Tos | {config["site_name"]}',
                      description="Practical how-to guides answering common questions, with honest product picks.",
                      canonical=canonical, body=body, og_type="website")


def render_about(config, roundups):
    canonical = f"{config['base_url'].rstrip('/')}/about.html"
    body = f"""<div class="crumb"><a href="index.html">Home</a> › About</div>
<h1>About {e(config['site_name'])}</h1>
<p style="font-size:19px;color:var(--muted)">{e(config['site_tagline'])}.</p>
<p>{e(config['site_name'])} focuses on woodworking and DIY: fixing common problems, setting up a small
workshop, and deciding whether a set of plans is worth paying for. We also cover garden, home and pet problems.
Older pages on other topics are in the <a href="archive.html">archive</a>.</p>
<h2>How our reviews work</h2>
<ul>
<li><strong>Most reviews are not hands-on tests.</strong> They summarise public information such as the vendor's
own page and ClickBank's listing. If we have used a product, the review will say so.</li>
<li><strong>We separate claims from facts.</strong> Prices, plan counts and results quoted by a vendor are
described as the vendor's claims.</li>
<li><strong>We say what we couldn't confirm.</strong> Many vendors publish very little outside their sales page.</li>
<li><strong>ClickBank handles the orders.</strong> It processes the payment and refund requests. Check the
refund terms on the order page before you buy.</li>
</ul>
<h2>How we make money</h2>
<p>{e(config['affiliate_disclosure'])} That gives us a reason to want you to buy, so weigh our reviews with
that in mind. Where a free option will do the job, we try to say so.</p>
<h2>Important note</h2>
<p>We are an independent review site, not the manufacturer or seller of any product featured. For
health-related products, our content is general information only and is not medical advice &mdash; always
consult a qualified professional. Always verify current details on the official product page before buying.</p>
<div class="cta-box"><a class="btn" href="best-guides.html">Browse our best guides →</a></div>"""
    return page_shell(config, roundups, title=f'About Us | {config["site_name"]}',
                      description=f"How {config['site_name']} puts its guides and reviews together, and how it makes money.",
                      canonical=canonical, body=body, og_type="website")


def render_index(products, config, roundups, by_id):
    canonical = config["base_url"]
    featured = ""
    for r in [r for r in roundups if r["id"] not in HIDDEN_ROUNDUPS][:4]:
        featured += (f'<div class="card"><h3><a href="{r["id"]}.html">{e(r["title"])}</a></h3>'
                     f'<p>{e(r["intro"][:150].rsplit(" ", 1)[0])}…</p>'
                     f'<a class="btn ghost block" href="{r["id"]}.html">Compare picks</a></div>')
    in_topics = {gid for tp in TOPICS for gid in tp["guides"]}
    latest = [g for g in reversed(GUIDES_ALL) if g["id"] not in in_topics and g["id"] not in HIDDEN_GUIDES][:6]

    body = (f'<div class="disclosure">{e(config["affiliate_disclosure"])}</div>'
            + topic_sections(GUIDES_ALL)
            + '<div class="section-title"><h2>Compare plans and courses</h2>'
            '<a href="best-guides.html">View all →</a></div>'
            f'<div class="grid">{featured}</div>'
            '<div class="section-title"><h2>Pets, garden and home</h2><a href="guides.html">All guides →</a></div>'
            f'<div class="grid">{"".join(guide_card(g) for g in latest)}</div>'
            '<p><a href="all-reviews.html">Browse all product reviews →</a></p>')

    # hero lives outside .wrap, so prepend a full-width block by wrapping manually
    hero = (f'<section class="hero"><div class="wrap"><h1>Fix it, build it, or plan it properly</h1>'
            f'<p>Straightforward woodworking and DIY guides for small workshops and weekend projects, plus '
            f'reviews that tell you what a set of plans really includes.</p>'
            f'<p style="margin-top:18px"><a class="btn" href="woodworking.html">Browse woodworking guides →</a></p>'
            f'</div></section>')

    site_schema = {"@context": "https://schema.org", "@type": "WebSite",
                   "name": config["site_name"], "url": config["base_url"],
                   "description": config["site_tagline"]}
    org_schema = {"@context": "https://schema.org", "@type": "Organization",
                  "name": config["site_name"], "url": config["base_url"]}
    page = page_shell(config, roundups, title=f'{config["site_name"]} | {config["site_tagline"]}',
                      description=config["site_tagline"], canonical=canonical, body=body,
                      og_type="website", schema_objs=[site_schema, org_schema])
    # inject hero right after </header>
    return page.replace('<main class="wrap">', hero + '<main class="wrap">', 1)


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def main():
    global IMAGES
    config = load_json("config.json")
    products = load_json("products.json")
    roundups = load_json("roundups.json")
    guides = load_json("guides.json") if (ROOT / "guides.json").exists() else []
    IMAGES = load_json("images.json") if (ROOT / "images.json").exists() else {}
    PUBLIC.mkdir(exist_ok=True)

    GUIDES_ALL[:] = guides
    ALL_PRODUCTS[:] = products
    products = [p for p in products if "REPLACE-WITH-YOUR" not in p.get("affiliate_url", "")]
    by_id = {p["id"]: p for p in products}
    urls = [f"{config['base_url'].rstrip('/')}/"]
    lastmods = {}  # url -> real last-changed date; pages not listed get no <lastmod>

    # product reviews (with related = up to 3 same-category others)
    # Some products have two catalog entries whose names slugify to the same URL. Only one page can exist
    # at that URL, so render the entry with the fuller review instead of whichever happens to come last.
    strongest = {}
    for p in products:
        slug = slugify(p["name"])
        words = len(article_body(p, config).split())
        if slug not in strongest or words >= strongest[slug][0]:
            strongest[slug] = (words, p)
    for slug, (_, p) in strongest.items():
        related = [q for q in products
                   if slugify(q["name"]) != slug and q.get("category") == p.get("category")
                   and q["id"] not in HIDDEN and slugify(q["name"]) not in CANONICAL_TO][:3]
        slug, page = render_article(p, config, roundups, related)
        (PUBLIC / f"{slug}.html").write_text(page, encoding="utf-8")
        print(f"  + {slug}.html")
        if p["id"] in HIDDEN or slug in CANONICAL_TO:
            continue  # noindex and duplicate pages don't belong in the sitemap
        urls.append(f"{config['base_url'].rstrip('/')}/{slug}.html")
        lastmods[urls[-1]] = content_dates(f"content/{p['id']}.html")[1]

    # roundups
    for r in roundups:
        (PUBLIC / f"{r['id']}.html").write_text(render_roundup(r, by_id, config, roundups), encoding="utf-8")
        if r["id"] not in HIDDEN_ROUNDUPS:
            urls.append(f"{config['base_url'].rstrip('/')}/{r['id']}.html")
        print(f"  + {r['id']}.html (roundup)")

    # informational guides (problem-first articles)
    for g in guides:
        gid, page = render_guide(g, config, roundups, by_id)
        (PUBLIC / f"{gid}.html").write_text(page, encoding="utf-8")
        if gid not in HIDDEN_GUIDES:
            urls.append(f"{config['base_url'].rstrip('/')}/{gid}.html")
            lastmods[urls[-1]] = max(content_dates(f"content/guides/{gid}.html")[1], g.get("date", TODAY))
        print(f"  + {gid}.html (guide)")

    # static pages
    (PUBLIC / "best-guides.html").write_text(render_best_guides(roundups, config), encoding="utf-8")
    (PUBLIC / "woodworking.html").write_text(render_woodworking(config, roundups, guides, by_id), encoding="utf-8")
    (PUBLIC / "all-reviews.html").write_text(render_all_reviews(products, config, roundups), encoding="utf-8")
    (PUBLIC / "archive.html").write_text(render_archive(products, guides, config, roundups), encoding="utf-8")
    if config.get("indexnow_key"):  # proves ownership to Bing etc.; used by indexnow.py
        (PUBLIC / f"{config['indexnow_key']}.txt").write_text(config["indexnow_key"], encoding="utf-8")
    (PUBLIC / "guides.html").write_text(render_guides_index(guides, config, roundups), encoding="utf-8")
    (PUBLIC / "about.html").write_text(render_about(config, roundups), encoding="utf-8")
    (PUBLIC / "index.html").write_text(render_index(products, config, roundups, by_id), encoding="utf-8")
    urls += [f"{config['base_url'].rstrip('/')}/woodworking.html",
             f"{config['base_url'].rstrip('/')}/all-reviews.html",
             f"{config['base_url'].rstrip('/')}/best-guides.html",
             f"{config['base_url'].rstrip('/')}/guides.html",
             f"{config['base_url'].rstrip('/')}/about.html"]
    print(f"  + index.html, best-guides.html, about.html  ({len(products)} products, {len(roundups)} guides)")

    # sitemap + robots
    sm = ['<?xml version="1.0" encoding="UTF-8"?>',
          '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    newest = max(lastmods.values(), default=TODAY)  # hub pages change whenever a page they list does
    base_url = config["base_url"].rstrip("/")
    lastmods[f"{base_url}/"] = lastmods[f"{base_url}/guides.html"] = newest
    lastmods[f"{base_url}/best-guides.html"] = newest
    for u in urls:
        lm = f"<lastmod>{lastmods[u]}</lastmod>" if u in lastmods else ""
        sm.append(f"  <url><loc>{u}</loc>{lm}<changefreq>weekly</changefreq></url>")
    sm.append("</urlset>")
    (PUBLIC / "sitemap.xml").write_text("\n".join(sm), encoding="utf-8")
    base = config["base_url"].rstrip("/")
    (PUBLIC / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {base}/sitemap.xml\n", encoding="utf-8")
    (PUBLIC / ".nojekyll").write_text("", encoding="utf-8")
    print(f"  + sitemap.xml ({len(urls)} urls), robots.txt")
    print(f"Done. Open {PUBLIC / 'index.html'}")


if __name__ == "__main__":
    main()
