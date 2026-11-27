"""Prerender the existing two templates. No runtime framework or build dependencies."""
import copy
import html
import hashlib
import json
import os
import re
import sys
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
VOID = {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}

class Node:
    def __init__(self, tag='', attrs=None, children=None):
        self.tag, self.attrs, self.children = tag, dict(attrs or []), children or []
    def has(self, name):
        return name in self.attrs.get('class', '').split()
    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()
    def render(self):
        attributes = ''.join(' '+key+(('="'+html.escape(str(value), quote=True)+'"') if value is not None else '') for key,value in self.attrs.items())
        content = ''.join(child.render() if isinstance(child, Node) else (child if self.tag in ('script','style') else html.escape(child, quote=False)) for child in self.children)
        if not self.tag: return content
        return '<'+self.tag+attributes+'>' + ('' if self.tag in VOID else content+'</'+self.tag+'>')

class Parser(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = Node(); self.stack = [self.root]; self.feed(source)
    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs); self.stack[-1].children.append(node)
        if tag not in VOID: self.stack.append(node)
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID: self.handle_endtag(tag)
    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1,0,-1):
            if self.stack[i].tag == tag:
                self.stack = self.stack[:i]; break
    def handle_data(self, value): self.stack[-1].children.append(value)

def fragment(source): return Parser(source).root.children
LATIN='U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD'
FONT_FACES=''.join(f"@font-face{{font-family:'{family}';font-style:{style};font-weight:{weight};font-display:swap;src:url(/assets/fonts/{file}.woff2) format('woff2');unicode-range:{LATIN}}}"
    for family,style,weight,file in (('Inter','normal','400 700','inter-latin'),('Inter','italic','400 600','inter-italic-latin'),('Libre Bodoni','normal','400 700','libre-bodoni-latin'),('Libre Bodoni','italic','400 500','libre-bodoni-italic-latin')))
def find(root, predicate): return next(node for node in root.walk() if predicate(node))
def node(tag, **attrs): return Node(tag, attrs.items())

# Resolve the production origin. Prefer an explicit SITE_URL; otherwise fall back to the
# domain Vercel assigns to the production deployment. Vercel exposes these hostnames WITHOUT
# a scheme (e.g. "my-project.vercel.app" or a custom production domain), so prepend https://
# before validating. VERCEL_PROJECT_PRODUCTION_URL is used (not VERCEL_URL): it is the stable
# production hostname, so canonical/hreflang/OG/sitemap stay consistent even on preview builds.
raw_origin = (os.environ.get('SITE_URL') or os.environ.get('VERCEL_PROJECT_PRODUCTION_URL') or '').strip()
if raw_origin and '://' not in raw_origin:
    raw_origin = 'https://' + raw_origin
origin = raw_origin.rstrip('/')
if origin:
    parsed = urlparse(origin)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.hostname in ('localhost','127.0.0.1','::1') or parsed.path or parsed.query or parsed.fragment or parsed.username:
        raise SystemExit('SITE_URL must be the actual production HTTPS origin, without a path or credentials.')
elif '--production' in sys.argv:
    raise SystemExit('Missing SITE_URL. Set the real production domain (or let Vercel provide VERCEL_PROJECT_PRODUCTION_URL) before building for publication.')

locales = {lang:json.loads((ROOT/'locales'/f'{lang}.json').read_text()) for lang in ('es','en')}
paths = {'es': {'home':'/','services':'/#servicios'}, 'en': {'home':'/en/','services':'/en/#servicios'}}
# One crawlable page per treatment and language, aligned by index with locales[lang]['services'].
details = json.loads((ROOT/'locales'/'services-detail.json').read_text())
for code in ('es','en'):
    if len(details[code]['items']) != len(locales[code]['services']):
        raise SystemExit(f'services-detail.json ({code}) must have one entry per service.')
def service_path(lang, index): return details[lang]['base']+details[lang]['items'][index]['slug']+'/'
missing = set()

def prepare(page):
    root = Parser((ROOT/'templates'/f'{page}.html').read_text()).root
    # Remove only elements already removed by the existing runtime.
    def clean(parent):
        kept=[]
        for child in parent.children:
            if not isinstance(child,Node): kept.append(child); continue
            if child.attrs.get('id') == 'catalogo' or child.has('service-number'): continue
            if parent.has('service-card') and child.tag == 'a': continue
            if parent.has('section-heading') and child.tag == 'p': continue
            if child.has('kicker') and any('Atención para vos' in str(s) for s in child.children): continue
            clean(child); kept.append(child)
        parent.children=kept
    clean(root)
    head = find(root,lambda n:n.tag=='head')
    head.children=[n for n in head.children if not (isinstance(n,Node) and n.attrs.get('rel')=='preconnect' and 'fonts.g' in n.attrs.get('href',''))]
    viewport=next(i for i,n in enumerate(head.children) if isinstance(n,Node) and n.attrs.get('name')=='viewport')
    head.children[viewport+1:viewport+1]=[Node('link',[('rel','preload'),('as','font'),('type','font/woff2'),('href',f'/assets/fonts/{name}.woff2'),('crossorigin',None)]) for name in ('inter-latin','libre-bodoni-italic-latin')]
    head.children=[n for n in head.children if not (isinstance(n,Node) and (n.tag=='title' or n.tag=='meta' and n.attrs.get('name')=='description' or n.tag=='meta' and n.attrs.get('property','').startswith('og:') or n.tag=='script' and n.attrs.get('type')=='application/ld+json'))]
    for n in root.walk():
        if n.tag=='script' and n.attrs.get('src') in ('script.js','services.js'): n.attrs['src']='/'+n.attrs['src']
        if n.tag=='link' and n.attrs.get('href')=='styles.css': n.attrs['href']='/styles.css'
        if n.tag=='link' and 'fonts.googleapis.com/css2' in n.attrs.get('href',''):
            # Self-hosted latin subsets (from Google Fonts, OFL): no render-blocking third-party CSS.
            n.tag='style'; n.attrs={}; n.children=[FONT_FACES]
        if n.attrs.get('id')=='catalog-toggle':
            n.tag='a'; n.attrs={'class':'button button-primary all-services-cta','href':'/servicios/'}; n.children=['Ver todos los servicios']
        if n.tag=='a' and 'maps.app.goo.gl' in n.attrs.get('href',''): n.attrs['href']=locales['es']['clinic']['maps']
        # Keep the exact physical street address. Only marketing positioning changes.
        for i,child in enumerate(n.children):
            if isinstance(child,str) and n.tag not in ('script','style') and child.strip()!='Santa Clara, Florencia, San Carlos, Alajuela, Costa Rica, 21002.':
                child=child.replace('Santa Clara, Florencia, San Carlos','San Carlos, Alajuela, Costa Rica').replace('Santa Clara, San Carlos, Costa Rica','San Carlos, Alajuela, Costa Rica').replace('Santa Clara, San Carlos','San Carlos, Alajuela, Costa Rica')
                n.children[i]=child
    nav = find(root,lambda n:n.has('nav'))
    brand = find(nav,lambda n:n.has('brand'))
    brand.children=[n for n in brand.children if isinstance(n,Node) and n.has('brand-mark')]
    # Footer remains the full clinic identity.
    footer = find(root,lambda n:n.has('footer-grid'))
    hours = next(n for n in reversed(footer.children) if isinstance(n,Node))
    hours.children.extend(fragment('<p>Domingo<br>Cerrado</p>'))
    if page=='home':
        statistic=find(root,lambda n:n.has('stats'))
        last=[n for n in statistic.children if isinstance(n,Node)][-1]
        find(last,lambda n:n.tag=='small').children=['a niños, adultos y adultos mayores']
        map_node=find(root,lambda n:n.has('map-pattern'))
        replacement=fragment('<iframe class="clinic-map" title="Ubicación de Clínica Dental Dra. Maday Pallares González" src="https://maps.google.com/maps?q=10.3615575,-84.4977497&z=17&output=embed" loading="lazy" referrerpolicy="no-referrer-when-downgrade" allowfullscreen></iframe>')[0]
        map_node.tag,map_node.attrs,map_node.children=replacement.tag,replacement.attrs,replacement.children
        for image in [n for n in root.walk() if n.tag=='img' and 'assets/' in n.attrs.get('src','') and 'logo' not in n.attrs['src'] and 'fachada' not in n.attrs['src']]:
            hero='atencion' in image.attrs['src']; stem='atencion-dental' if hero else 'dra-maday-pallares'
            image.attrs.update(src=f'/assets/{stem}-960.webp',srcset=f'/assets/{stem}-480.webp 480w, /assets/{stem}-720.webp 720w, /assets/{stem}-960.webp 960w',sizes='(max-width: 680px) calc(100vw - 40px), (max-width: 1200px) 45vw, 560px')
            if hero:
                # Let the browser fetch the LCP photo while CSS is still downloading.
                viewport=next(i for i,n in enumerate(head.children) if isinstance(n,Node) and n.attrs.get('name')=='viewport')
                head.children.insert(viewport+1,Node('link',[('rel','preload'),('as','image'),('href',image.attrs['src']),('imagesrcset',image.attrs['srcset']),('imagesizes',image.attrs['sizes']),('fetchpriority','high')]))
            image.attrs['alt']='Atención odontológica en la clínica de la Dra. Maday Pallares en San Carlos' if hero else 'Dra. Maday Pallares González en su consultorio dental en San Carlos'
    return root

def translate(root, lang, data):
    def text(value):
        key=value.strip()
        if not key or lang=='es' or re.fullmatch(r'[\d\s+©★·.,–:—-]+', key) or key in ('WhatsApp','Google Maps','Waze','San Carlos, Alajuela, Costa Rica'): return value
        if key.startswith('© '): return value
        if key not in data['text']:
            missing.add(key); return value
        return value.replace(key, data['text'][key])
    for n in root.walk():
        if n.tag in ('script','style'): continue
        n.children=[text(c) if isinstance(c,str) else c for c in n.children]
        for attr in ('alt','aria-label','title','placeholder'):
            if attr in n.attrs: n.attrs[attr]=text(n.attrs[attr])

def metadata(head, lang, page, data, service=None):
    if service is None:
        seo=data['seo'][page]; page_paths={code:paths[code][page] for code in paths}; faqs=data['faqs']
    else:
        item=details[lang]['items'][service]
        seo={'title':item['title'],'description':item['description']}; page_paths={code:service_path(code,service) for code in paths}; faqs=item['faqs']
    url=origin+page_paths[lang]
    head.children.extend(fragment('<title>'+html.escape(seo['title'])+'</title>'))
    head.children.extend(fragment('<meta name="author" content="Clínica Dental Dra. Maday Pallares G."><meta name="theme-color" content="#072a63"><meta name="geo.region" content="CR-A"><meta name="geo.placename" content="Santa Clara, Florencia, San Carlos, Alajuela, Costa Rica"><meta name="geo.position" content="10.3615575;-84.4977497"><meta name="ICBM" content="10.3615575, -84.4977497"><link rel="icon" href="/favicon.ico" sizes="48x48"><link rel="icon" href="/assets/favicon-96.png" type="image/png" sizes="96x96"><link rel="icon" href="/assets/icon-192.png" type="image/png" sizes="192x192"><link rel="apple-touch-icon" href="/assets/apple-touch-icon.png"><link rel="manifest" href="/site.webmanifest">'))
    def meta(key,value,prop=False): head.children.append(Node('meta', [('property' if prop else 'name',key),('content',value)]))
    meta('description',seo['description']); meta('robots','index, follow' if origin else 'noindex, nofollow')
    for key,value in {'title':seo['title'],'description':seo['description'],'type':'website','site_name':'Clínica Dental Dra. Maday Pallares G.','locale':'es_CR' if lang=='es' else 'en_US','locale:alternate':'en_US' if lang=='es' else 'es_CR','image:alt':seo['title'],'image:width':'1200','image:height':'630'}.items(): meta('og:'+key,value,True)
    for key,value in {'card':'summary_large_image','title':seo['title'],'description':seo['description'],'image:alt':seo['title']}.items(): meta('twitter:'+key,value)
    if origin:
        head.children.append(Node('link',[('rel','canonical'),('href',url)]))
        for code in ('es','en'):
            head.children.append(Node('link',[('rel','alternate'),('hreflang',locales[code]['locale']),('href',origin+page_paths[code])]))
        head.children.append(Node('link',[('rel','alternate'),('hreflang','x-default'),('href',origin+page_paths['es'])]))
        meta('og:url',url,True); meta('og:image',origin+f'/assets/og-{lang}.jpg',True); meta('twitter:image',origin+f'/assets/og-{lang}.jpg')
    else:
        meta('og:image',f'/assets/og-{lang}.jpg',True); meta('twitter:image',f'/assets/og-{lang}.jpg')
    base=origin or ''
    clinic_id=base+'/#clinic'; doctor_id=base+'/#dra-maday-pallares'
    strip=lambda value: re.sub(r'<[^>]+>','',value)
    clinic={'@type':'Dentist','@id':clinic_id,'name':'Clínica Dental Dra. Maday Pallares G.','alternateName':'Clínica Dental Dra. Maday Pallares González',
        'description':seo['description'],'telephone':'+50670162252','priceRange':'$$',
        'address':{'@type':'PostalAddress','streetAddress':'Santa Clara, Florencia','addressLocality':'San Carlos','addressRegion':'Alajuela','postalCode':'21002','addressCountry':'CR'},
        'geo':{'@type':'GeoCoordinates','latitude':10.3615575,'longitude':-84.4977497},
        'hasMap':data['clinic']['maps'],
        'sameAs':[data['clinic']['maps'],'https://ul.waze.com/ul?place=ChIJq6qqqnFuoI8RWuKAmCNjJdI&ll=10.36155750,-84.49774970&navigate=yes'],
        'areaServed':[{'@type':'Place','name':'Santa Clara, Florencia'},{'@type':'Place','name':'Florencia, San Carlos'},{'@type':'AdministrativeArea','name':'San Carlos, Alajuela'},{'@type':'AdministrativeArea','name':'Alajuela, Costa Rica'}],
        'openingHoursSpecification':[{'@type':'OpeningHoursSpecification','dayOfWeek':['Monday','Tuesday','Wednesday','Thursday','Friday'],'opens':'09:30','closes':'18:30'},{'@type':'OpeningHoursSpecification','dayOfWeek':'Saturday','opens':'10:00','closes':'15:00'}],
        'medicalSpecialty':'https://schema.org/Dentistry',
        'isAcceptingNewPatients':True,'knowsLanguage':['es-CR','en'],
        'potentialAction':{'@type':'ReserveAction','target':data['clinic']['booking'],'name':data['ui']['booking']},
        'employee':{'@id':doctor_id},
        'hasOfferCatalog':{'@type':'OfferCatalog','name':data['ui']['servicesCarousel'],'itemListElement':[{'@type':'Offer','itemOffered':{'@type':'Service','@id':base+service_path(lang,i)+'#service','url':base+service_path(lang,i),'name':title,'description':description,'serviceType':category,'provider':{'@id':clinic_id},'areaServed':'San Carlos, Alajuela, Costa Rica'}} for i,(title,description,category,_) in enumerate(data['services'])]}}
    doctor={'@type':'Person','@id':doctor_id,'name':'Maday Pallares González','honorificPrefix':'Dra.' if lang=='es' else 'Dr.','jobTitle':data['ui']['specialty'],'worksFor':{'@id':clinic_id},'knowsAbout':[title for title,*_ in data['services']]}
    faq={'@type':'FAQPage','@id':url+'#faq','inLanguage':data['locale'],'mainEntity':[{'@type':'Question','name':question,'acceptedAnswer':{'@type':'Answer','text':strip(answer)}} for question,answer in faqs]}
    website={'@type':'WebSite','@id':base+'/#website','url':url,'name':'Clínica Dental Dra. Maday Pallares G.','inLanguage':['es-CR','en'],'publisher':{'@id':clinic_id}}
    webpage={'@type':'WebPage','@id':url+'#webpage','url':url,'name':seo['title'],'description':seo['description'],'inLanguage':data['locale'],'isPartOf':{'@id':base+'/#website'},'about':{'@id':clinic_id},'mainEntity':{'@id':clinic_id}}
    if origin:
        clinic.update(url=origin+paths[lang]['home'],logo=origin+'/assets/logo-clinica.png',image=[origin+'/assets/fachada-clinica-1600.jpg',origin+'/assets/atencion-dental-960.webp',origin+'/assets/dra-maday-pallares-960.webp'])
        doctor['image']=origin+'/assets/dra-maday-pallares-960.webp'; website['url']=origin+'/'
    graph=[clinic,doctor,website,webpage,faq]
    if service is not None:
        ui=details[lang]['ui']; title,description,category,_=data['services'][service]
        crumbs=[(ui['home'],paths[lang]['home']),(ui['services'],paths[lang]['services']),(item['name'],page_paths[lang])]
        breadcrumb={'@type':'BreadcrumbList','@id':url+'#breadcrumb','itemListElement':[{'@type':'ListItem','position':i+1,'name':name,'item':base+path} for i,(name,path) in enumerate(crumbs)]}
        offered={'@type':'Service','@id':url+'#service','url':url,'name':title,'alternateName':item['name'],'description':item['intro'],'serviceType':category,
            'provider':{'@id':clinic_id},'areaServed':clinic['areaServed'],'availableLanguage':['es','en'],
            'availableChannel':{'@type':'ServiceChannel','serviceUrl':data['clinic']['booking'],'servicePhone':{'@type':'ContactPoint','telephone':'+50670162252','contactType':'appointments'},
                'serviceLocation':{'@id':clinic_id}}}
        webpage.update(mainEntity={'@id':url+'#service'},breadcrumb={'@id':url+'#breadcrumb'},about={'@id':url+'#service'})
        graph=[clinic,doctor,website,webpage,offered,breadcrumb,faq]
    business={'@context':'https://schema.org','@graph':graph}
    head.children.append(Node('script',[('type','application/ld+json')],[json.dumps(business,ensure_ascii=False)]))

def service_main(lang, index):
    data=locales[lang]; ui=details[lang]['ui']; item=details[lang]['items'][index]; e=lambda value: html.escape(value, quote=True)
    clinic=data['clinic']; title,_,category,_=data['services'][index]
    crumbs=f'<nav class="breadcrumb" aria-label="Breadcrumb"><ol><li><a href="{paths[lang]["home"]}">{e(ui["home"])}</a></li><li><a href="{paths[lang]["services"]}">{e(ui["services"])}</a></li><li aria-current="page">{e(item["name"])}</li></ol></nav>'
    hero=(f'<section class="hero service-hero"><div class="container">{crumbs}<p class="service-kicker">{e(ui["kicker"])}</p><h1>{e(item["h1"])}</h1><p class="service-lead">{e(item["intro"])}</p>'
        f'<div class="hero-actions"><a class="button button-primary" data-book href="{e(clinic["booking"])}">{e(data["ui"]["booking"])}</a><a class="button button-outline" data-whatsapp href="{e(clinic["whatsapp"])}"><i data-lucide="message-circle"></i> {e(data["ui"]["whatsapp"])}</a></div></div></section>')
    when=''.join(f'<li>{e(point)}</li>' for point in item['when'])
    how=''.join(f'<p>{e(paragraph)}</p>' for paragraph in item['how'])
    faqs=''.join(f'<details{" open" if i==0 else ""}><summary>{e(q)}</summary><p>{e(a)}</p></details>' for i,(q,a) in enumerate(item['faqs']))
    hours=''.join(f'<li>{e(line)}</li>' for line in ui['hours'])
    article=(f'<article class="service-article"><h2>{e(item["whenTitle"])}</h2><ul>{when}</ul><h2>{e(item["howTitle"])}</h2>{how}<p class="service-doctor">{e(ui["doctorLine"])}</p>'
        f'<h2 id="faq">{e(ui["faqTitle"])}</h2><div class="service-faq">{faqs}</div></article>')
    aside=(f'<aside class="service-aside"><h2>{e(ui["asideTitle"])}</h2><p><strong>Clínica Dental Dra. Maday Pallares G.</strong><br>{e(ui["address"])}</p>'
        f'<p>{e(ui["phone"])}: <a href="tel:+50670162252">+506 7016 2252</a></p><h3>{e(ui["hoursTitle"])}</h3><ul>{hours}</ul>'
        f'<a class="button button-outline-dark" href="{e(clinic["maps"])}">{e(ui["maps"])}</a>'
        f'<div class="service-cta-box"><h3>{e(ui["ctaTitle"])}</h3><p>{e(ui["ctaText"])}</p><a class="button button-primary" data-book href="{e(clinic["booking"])}">{e(data["ui"]["booking"])}</a></div></aside>')
    related=''.join(f'<a class="related-card" href="{service_path(lang,i)}"><span>{e(data["services"][i][2])}</span><strong>{e(details[lang]["items"][i]["name"])}</strong></a>' for i in item['related'])
    more=f'<a class="related-all" href="{paths[lang]["services"]}">{e(data["ui"]["allServices"])} →</a>'
    return fragment(hero+f'<section class="section service-body"><div class="container service-grid">{article}{aside}</div></section>'
        f'<section class="section service-related"><div class="container"><h2>{e(ui["relatedTitle"])}</h2><div class="related-grid">{related}</div>{more}</div></section>')

def render(lang,page,service=None):
    data=locales[lang]; root=prepare('home' if page=='service' else page)
    translate(root,lang,data)
    find(root,lambda n:n.tag=='html').attrs['lang']=data['locale']
    home=paths[lang]['home']; catalog=paths[lang]['services']
    for n in root.walk():
        href=n.attrs.get('href','')
        if href in ('/servicios/','#servicios'): n.attrs['href']=catalog
        elif href in ('/','#top'): n.attrs['href']=home
        elif href.startswith('/#'): n.attrs['href']=home+href[1:]
        elif href.startswith('#'): n.attrs['href']=home+href
    nav=find(root,lambda n:n.has('nav'))
    switch=Node('div',[('class','language-switcher'),('aria-label',data['ui']['language'])])
    for code in ('es','en'):
        attrs=[('href',service_path(code,service) if page=='service' else paths[code][page]),('lang',locales[code]['locale']),('hreflang',locales[code]['locale']),('data-language',code),('aria-label','Español' if code=='es' else 'English')]
        if code==lang: attrs.append(('aria-current','true'))
        switch.children.append(Node('a',attrs,[code.upper()]))
        if code=='es': switch.children.append(Node('span',[('aria-hidden','true')],['/']))
    nav.children.append(switch)
    if page=='home':
        accordion=find(root,lambda n:n.attrs.get('id')=='accordion')
        for i,(question,answer) in enumerate(data['faqs']):
            accordion.children.extend(fragment(f'<div class="faq-item{" open" if i==0 else ""}"><button type="button" aria-expanded="{str(i==0).lower()}" aria-controls="answer-{i}"><span>{html.escape(question)}</span><i data-lucide="plus"></i></button><div class="faq-answer" id="answer-{i}"{" hidden" if i else ""}><p>{answer}</p></div></div>'))
        grid=find(root,lambda n:n.has('services-list'))
        for service_index,(title,description,category,_) in enumerate(data['services']):
            link=service_path(lang,service_index); label=details[lang]['ui']['cardHint']
            detail = '<path d="M13 11h6m-3-3v6"/>' if service_index % 3 == 0 else '<path d="m11 11 3 2 6-2"/>' if service_index % 3 == 1 else ''
            icon = '<svg viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M16 6c-3-2-8-2-10 2-2 4 0 8 1 11s1 8 4 8c2 0 2-7 5-7s3 7 5 7c3 0 3-5 4-8s3-7 1-11c-2-4-7-4-10-2Z"/>'+detail+'</svg>'
            arrow = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 17 17 7M7 7h10v10"/></svg>'
            grid.children.extend(fragment(f'<a class="listing-card" href="{html.escape(link, quote=True)}" aria-labelledby="service-title-{service_index} service-booking-{service_index}"><span class="listing-icon" aria-hidden="true">{icon}</span><span class="listing-category">{html.escape(category)}</span><h3 id="service-title-{service_index}">{html.escape(title)}</h3><p>{html.escape(description)}</p><span class="service-booking-hint" id="service-booking-{service_index}">{html.escape(label)}{arrow}</span></a>'))
        container=find(root,lambda n:n.attrs.get('id')=='servicios').children[0]
        container.children.extend(fragment(f'<div class="center-actions services-actions"><button type="button" class="button button-outline-dark" id="load-more-services" aria-controls="services-list" hidden>{html.escape(data["ui"]["loadMoreServices"])}<span class="load-more-arrow" aria-hidden="true">↓</span></button></div>'))
        chips=find(root,lambda n:n.has('filter-chips'))
        for i,category in enumerate(data['categories']):
            chips.children.append(Node('button',[('type','button'),('aria-pressed',str(i==0).lower()),('aria-controls','services-list')],[category]))
        find(root,lambda n:n.has('results-count')).children=[f"{len(data['services'])} {data['ui']['treatments']}"]
    if page=='service':
        find(root,lambda n:n.tag=='main').children=service_main(lang,service)
        head=find(root,lambda n:n.tag=='head')  # Treatment pages do not show the home hero photo.
        head.children=[n for n in head.children if not (isinstance(n,Node) and n.attrs.get('rel')=='preload')]
    metadata(find(root,lambda n:n.tag=='head'),lang,page,data,service)
    body=find(root,lambda n:n.tag=='body')
    payload={key:data[key] for key in ('locale','clinic','faqs','services','categories','ui')}
    payload.update(language=lang,page=page,routes=paths[lang])
    index=next(i for i,n in enumerate(body.children) if isinstance(n,Node) and n.tag=='script')
    body.children[index:index]=[Node('script',[('id','page-data'),('type','application/json')],[json.dumps(payload,ensure_ascii=False).replace('<','\\u003c')]),Node('script',[('src','/i18n.js')])]
    # Inline the small local stylesheets (~14 KB gzipped) so first paint needs no extra round trip.
    head=find(root,lambda n:n.tag=='head')
    sheets=[n for n in head.children if isinstance(n,Node) and n.tag=='link' and n.attrs.get('rel')=='stylesheet' and n.attrs.get('href','').startswith('/')]
    if sheets:
        css=''.join(re.sub(r'/\*.*?\*/','',(ROOT/n.attrs['href'].lstrip('/')).read_text(),flags=re.S).strip() for n in sheets)
        first=head.children.index(sheets[0])
        head.children=[n for n in head.children if n not in sheets]
        head.children.insert(first,Node('style',[],[css]))
    # Changed assets get new URLs so browsers cannot reuse a previous implementation.
    for element in root.walk():
        attr = 'src' if element.tag == 'script' else 'href' if element.tag == 'link' and element.attrs.get('rel') == 'stylesheet' else None
        url = element.attrs.get(attr, '') if attr else ''
        if url.startswith('/') and (ROOT/url.lstrip('/')).is_file():
            digest = hashlib.sha256((ROOT/url.lstrip('/')).read_bytes()).hexdigest()[:12]
            element.attrs[attr] = url+'?v='+digest
    return '<!doctype html>\n'+root.render()

for lang in ('es','en'):
    output=render(lang,'home')
    target=ROOT/paths[lang]['home'].strip('/')/'index.html'
    target.parent.mkdir(parents=True,exist_ok=True); target.write_text(output)
    # Spanish lives at the bare domain; /es/ is only a legacy alias (301 on Vercel, refresh locally).
    if lang=='es':
        alias=f'<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="robots" content="noindex"><link rel="canonical" href="{origin}/"><meta http-equiv="refresh" content="0;url=/"><title>Clínica Dental</title></head><body><a href="/">Clínica Dental</a></body></html>'
        (ROOT/'es').mkdir(exist_ok=True); (ROOT/'es/index.html').write_text(alias)
    # Keep old bookmarks working on static hosts and the local development server.
    destination=paths[lang]['services']
    label=locales[lang]['ui']['allServices']
    redirect=f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="robots" content="noindex"><meta http-equiv="refresh" content="0;url={destination}"><title>{label}</title></head><body><a href="{destination}">{label}</a></body></html>'
    legacy=ROOT/('es/servicios/index.html' if lang=='es' else 'en/services/index.html')
    legacy.write_text(redirect)
    if lang=='es': (ROOT/'servicios/index.html').write_text(redirect)
    for index in range(len(details[lang]['items'])):
        target=ROOT/service_path(lang,index).strip('/')/'index.html'
        target.parent.mkdir(parents=True,exist_ok=True); target.write_text(render(lang,'service',index))
if missing: raise SystemExit('Missing translations: '+repr(sorted(missing)))
today=date.today().isoformat()
xml='<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">'
if origin:
    alternates=''.join(f'<xhtml:link rel="alternate" hreflang="{locales[code]["locale"]}" href="{html.escape(origin+paths[code]["home"])}"/>' for code in paths)+f'<xhtml:link rel="alternate" hreflang="x-default" href="{html.escape(origin+paths["es"]["home"])}"/>'
    xml+=''.join(f'<url><loc>{html.escape(origin+paths[lang]["home"])}</loc><lastmod>{today}</lastmod>{alternates}</url>' for lang in paths)
    for index in range(len(details['es']['items'])):
        alternates=''.join(f'<xhtml:link rel="alternate" hreflang="{locales[code]["locale"]}" href="{html.escape(origin+service_path(code,index))}"/>' for code in paths)+f'<xhtml:link rel="alternate" hreflang="x-default" href="{html.escape(origin+service_path("es",index))}"/>'
        xml+=''.join(f'<url><loc>{html.escape(origin+service_path(lang,index))}</loc><lastmod>{today}</lastmod>{alternates}</url>' for lang in paths)
(ROOT/'sitemap.xml').write_text(xml+'</urlset>\n')
# Search engines and AI assistants (search, answers and training) may read the public site.
crawlers=['Googlebot','Bingbot','Google-Extended','GPTBot','OAI-SearchBot','ChatGPT-User','ClaudeBot','Claude-SearchBot','Claude-User','PerplexityBot','Perplexity-User','Applebot','Applebot-Extended','DuckAssistBot','Meta-ExternalAgent','Amazonbot','CCBot']
private='Disallow: /templates/\nDisallow: /locales/\nDisallow: /scripts/\n'
robots=''.join(f'User-agent: {bot}\n' for bot in crawlers)+'Allow: /\n'+private+'\nUser-agent: *\nAllow: /\n'+private+'\nSitemap: '+origin+'/sitemap.xml\n' if origin else 'User-agent: *\nDisallow: /\n'
(ROOT/'robots.txt').write_text(robots)
es,en=locales['es'],locales['en']
link=lambda lang: (origin or '')+paths[lang]['home']
llms=f"""# Clínica Dental Dra. Maday Pallares G.

> Clínica dental (consultorio odontológico) en Santa Clara de Florencia, San Carlos, Alajuela, Costa Rica. Odontología general y estética para niños, adultos y adultos mayores, atendida por la Dra. Maday Pallares González, cirujana dentista con más de 27 años de experiencia.
> Dental clinic in Santa Clara de Florencia, San Carlos, Alajuela, Costa Rica. General and cosmetic dentistry for children, adults and older adults, provided by Dr. Maday Pallares González, a dental surgeon with over 27 years of experience.

## Datos de contacto / Contact
- Teléfono / Phone: +506 7016 2252
- WhatsApp: {es['clinic']['whatsapp']}
- Agendar valoración en línea / Book online: {es['clinic']['booking']}
- Dirección / Address: Santa Clara, Florencia, San Carlos, Alajuela, Costa Rica, 21002. Edificio turquesa con el rótulo «Clínica Dental» (turquoise building with the "Clínica Dental" sign).
- Coordenadas / Coordinates: 10.3615575, -84.4977497
- Google Maps: {es['clinic']['maps']}
- Waze: https://ul.waze.com/ul?place=ChIJq6qqqnFuoI8RWuKAmCNjJdI&ll=10.36155750,-84.49774970&navigate=yes

## Horario / Opening hours
- Lunes a viernes / Monday–Friday: 9:30 a.m. – 6:30 p.m.
- Sábado / Saturday: 10:00 a.m. – 3:00 p.m.
- Domingo / Sunday: cerrado / closed
- Emergencias dentales y citas el mismo día según disponibilidad / Dental emergencies and same-day appointments when available.

## Servicios / Services
"""+''.join(f"- [{s_es[0]}]({(origin or '')+service_path('es',i)}) / [{s_en[0]}]({(origin or '')+service_path('en',i)}): {s_es[1]}\n" for i,(s_es,s_en) in enumerate(zip(es['services'],en['services'])))+"""
## Preguntas frecuentes
"""+''.join(f"- {q}: {re.sub(r'<[^>]+>','',a)}\n" for q,a in es['faqs'])+"""
## Frequently asked questions
"""+''.join(f"- {q}: {re.sub(r'<[^>]+>','',a)}\n" for q,a in en['faqs'])+f"""
## Páginas / Pages
- Sitio en español: {link('es')}
- English site: {link('en')}
"""
(ROOT/'llms.txt').write_text(llms)
print('Built two localized home pages, root alias and legacy service redirects.' + (' Production SEO enabled.' if origin else ' Development build: noindex until SITE_URL is supplied.'))
