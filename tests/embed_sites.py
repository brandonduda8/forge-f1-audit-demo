"""46 more situations: the forms, booking tools and chat windows that home-service, salon, restaurant, clinic and law office
websites really use, pasted the way each company tells its customers to. The right answers were written down before the first run;
see review_sites.py for what the lists mean. Row 4.2 has three honest answers: the tool's name when the code gives it, "couldn't
check" when a program we can't look into may draw a form or a chat window, and a fault only when nothing on the page could."""
from review_sites import FORM, NOT_HOME, PIC, SITES, doc, inner, ld, site

_FROM = len(SITES)
UNSEEN = "can't see|look inside it"                  # what 4.2 says when it can't tell

TRADES = {
    "home": ("voltlineelectric.com", "Voltline Electric | Electrician in Naperville, IL", "Panel upgrades, outlets, lighting and EV chargers in Naperville and Lisle. Licensed and insured. Call today for a free estimate and a clear price.",
             "Electrician", "<h1>Electrical repairs in Naperville</h1><p>Serving Naperville, Lisle and Wheaton. Mon-Fri 7am-5pm. We reply within one hour. Licensed and insured. One-year warranty on every job.</p><h2>About us</h2><p>Owner Sam Ortiz started Voltline in 2009.</p>"),
    "salon": ("saltandsagestudio.com", "Salt &amp; Sage Studio | Hair Salon in Geneva, Illinois", "Color, cuts and extensions in downtown Geneva. Five stylists, easy parking and good coffee. Book a chair online or give us a call. New guests welcome.",
              "HairSalon", "<h1>Hair you can live with</h1><p>Tue-Sat 9am-6pm. 14 S Third St, Geneva, IL 60134.</p><h2>Our stylists</h2><p>Dana Reed opened the studio in 2015.</p>"),
    "restaurant": ("trattorianonna.com", "Trattoria Nonna | Italian Restaurant in Wheaton, IL", "Handmade pasta, wood-fired fish and a short wine list in downtown Wheaton. Dinner every night, lunch on weekends. Reserve a table or walk in.",
                   "Restaurant", "<h1>Pasta made this morning</h1><p>Dinner daily 5pm-10pm. 120 N Hale St, Wheaton, IL 60187.</p><h2>Our story</h2><p>Chef Lucia Bruni cooks her grandmother's recipes.</p>"),
    "clinic": ("lakesidefamilydental.com", "Lakeside Family Dental | Dentist in Antioch, IL", "Cleanings, crowns and gentle care for nervous patients in Antioch. Evening visits twice a week. New patients welcome. Ask for an appointment online.",
               "Dentist", "<h1>A calm dentist in Antioch</h1><p>Mon-Thu 8am-6pm. 900 Main St, Antioch, IL 60002.</p><h2>Meet Dr. Lee</h2><p>Dr. Hana Lee has cared for families here since 2006.</p>"),
    "law": ("dunnlawoffice.com", "Dunn Law Office | Estate Planning Attorney in Geneva", "Wills, trusts and probate for families in Geneva and St. Charles. Flat fees and plain answers. The first talk is free. Call or write to Mary Dunn.",
            "LegalService", "<h1>Wills and trusts in plain words</h1><p>Office hours: Mon-Fri 9am-5pm. 22 State St, Geneva, IL 60134.</p><h2>About Mary Dunn</h2><p>Attorney Mary Dunn has practiced since 1999.</p>"),
}


def emb(name, trade, code, contact="", faults=(), maybe=(), says=None, never=None, head="", more=None, pages=None):
    """The same healthy business with this code where its form would be: on the homepage, and on the contact page if given."""
    host, title, desc, kind, body = TRADES[trade]
    home = (f'<header><a href="/">Home</a><nav><a href="/services">Services</a><a href="/about">About us</a><a href="/contact">Contact</a></nav><a href="tel:+16305550125">(630) 555-0125</a></header>{body}'
            f'<h2>What our customers say</h2><p>&ldquo;On time, friendly and fair.&rdquo; Maria K.</p><section id="get-in-touch"><h2>Get in touch</h2>{code}</section><footer><a href="https://maps.app.goo.gl/x1">Find us on Google</a><a href="https://www.facebook.com/{host.split(".")[0]}">Facebook</a></footer>')
    site(name, host, {"/": doc(title, desc, home, head + ld(**{"@type": kind, "name": "x"})), "/services": inner("Services"), "/about": inner("About us"),
                      "/contact": doc("Contact", "Contact", f"<h1>Contact</h1><p>Call (630) 555-0125.</p>{contact}"), "/van.webp": PIC, **(pages or {})},
         faults, set(maybe) | (NOT_HOME if trade != "home" else set()), says, never, more=more or {})


def tool(name, trade, code, who, **k):
    emb(name, trade, code, says={"4.2": who}, **k)


def unseen(name, trade, code, **k):
    emb(name, trade, code, maybe={"4.2"}, says={"4.2": UNSEEN}, never={"4.2": "found no form"}, **k)


# ================================================================ home services
tool("Housecall Pro booking button", "home", '<button data-token="a1b2c3" data-orgname="Voltline-Electric" class="hcp-button" onclick="HCPWidget.openModal()">Book online</button>'
     '<script async src="https://online-booking.housecallpro.com/script.js?token=a1b2c3&orgName=Voltline-Electric"></script>', "Housecall Pro")
tool("Housecall Pro lead form in a frame", "home", '<iframe id="hcp-lead-iframe" style="border:none; overflow:auto" src="https://book.housecallpro.com/lead-form/Voltline-Electric/9f8e7d"></iframe>', "Housecall Pro")
tool("ServiceTitan scheduler loaded by a small program", "home", '<button class="se-widget-button" onclick="STWidgetManager(&quot;ws-open&quot;)">Schedule service</button><script>(function(q,w,e,r,t,y,u){q[t]=q[t]||function(){(q[t].q=q[t].q||[]).push(arguments)};'
     "q[t].l=1*new Date();y=w.createElement(e);u=w.getElementsByTagName(e)[0];y.async=true;y.src=r;u.parentNode.insertBefore(y,u);})(window,document,'script','https://static.servicetitan.com/webscheduler/shim.js','STWidgetManager');STWidgetManager('init','3f1c');</script>", "ServiceTitan")
tool("Schedule Engine, now part of ServiceTitan", "home", '<script data-api-key="k1" data-schedulerid="schedule_77" defer id="se-widget-embed" src="https://embed.scheduler.servicetitan.com/scheduler-v1.js"></script>', "ServiceTitan")
tool("Jobber request form, details in the script tag", "home", '<div id="7f1e2a9c-aaaa-bbbb-cccc-1234567890ab"></div><link rel="stylesheet" href="https://d3ey4dbjkt2f6s.cloudfront.net/assets/external/work_request_embed.css" media="screen" />'
     '<script src="https://d3ey4dbjkt2f6s.cloudfront.net/assets/static_link/work_request_embed_snippet.js" clienthub_id="7f1e2a9c-aaaa-bbbb-cccc-1234567890ab" form_url="https://clienthub.getjobber.com/client_hubs/7f1e2a9c/public/work_request/embedded_work_request_form"></script>', "Jobber")
tool("Jobber request form, set up by a program in the page", "home", "<div id='7f1e2a9c'></div><script>(function(){var s=document.createElement('script');s.src='https:\\/\\/d3ey4dbjkt2f6s.cloudfront.net\\/assets\\/static_link\\/work_request_embed_snippet.js';"
     "s.setAttribute('clienthub_id','7f1e2a9c');s.setAttribute('form_url','https:\\/\\/clienthub.getjobber.com\\/client_hubs\\/7f1e2a9c\\/public\\/work_request\\/embedded_work_request_form');document.body.appendChild(s)})();</script>", "Jobber")
unseen("Podium webchat and nothing else", "home", '<p>Text us from this page.</p><script defer src="https://connect.podium.com/widget.js#ORG_TOKEN=9b1" id="podium-widget" data-organization-api-token="9b1"></script>')
unseen("Birdeye widget", "home", '<div id="bf-revz-widget-1698"></div><script type="text/javascript" src="https://birdeye.com/embed/v6/1711/1/1698" async></script>')
unseen("tawk.to chat, started by the usual snippet", "home", "<script type=\"text/javascript\">var Tawk_API=Tawk_API||{}, Tawk_LoadStart=new Date();(function(){var s1=document.createElement('script'),s0=document.getElementsByTagName('script')[0];"
       "s1.async=true;s1.src='https://embed.tawk.to/5f1/default';s1.charset='UTF-8';s0.parentNode.insertBefore(s1,s0);})();</script>")
unseen("HubSpot's own program without a form in the page", "home", '<script type="text/javascript" id="hs-script-loader" async defer src="//js.hs-scripts.com/4412345.js"></script>')
tool("HighLevel form in a frame", "home", '<iframe src="https://api.leadconnectorhq.com/widget/form/Ab12Cd34" style="width:100%;height:100%;border:none" id="inline-Ab12Cd34" title="Free Estimate"></iframe><script src="https://link.msgsndr.com/js/form_embed.js"></script>', "HighLevel")
unseen("booking frame from a cleaning-company tool we don't list", "home", '<iframe src="https://voltline.bookingkoala.com/booknow/home?embed=true" style="border:none;height:1000px" width="100%" scrolling="no"></iframe><script src="https://voltline.bookingkoala.com/resources/embed.js" defer></script>')

# ================================================================ forms from a form company
tool("Calendly in the page", "home", '<div class="calendly-inline-widget" data-url="https://calendly.com/voltline/estimate" style="min-width:320px;height:700px;"></div><script type="text/javascript" src="https://assets.calendly.com/assets/external/widget.js" async></script>', "Calendly")
tool("Calendly badge in the corner", "law", '<link href="https://assets.calendly.com/assets/external/widget.css" rel="stylesheet"><script src="https://assets.calendly.com/assets/external/widget.js" type="text/javascript" async></script>'
     "<script type=\"text/javascript\">window.onload = function() { Calendly.initBadgeWidget({ url: 'https://calendly.com/dunn-law/first-talk', text: 'Schedule time with me', color: '#0069ff' }); }</script>", "Calendly")
tool("HubSpot form, the usual two scripts", "home", '<script charset="utf-8" type="text/javascript" src="//js.hsforms.net/forms/embed/v2.js"></script><script>hbspt.forms.create({region: "na1", portalId: "4412345", formId: "1c-22"});</script>', "HubSpot")
tool("HubSpot form, the newer frame", "law", '<script src="https://js.hsforms.net/forms/embed/4412345.js" defer></script><div class="hs-form-frame" data-region="na1" data-form-id="1c-22" data-portal-id="4412345"></div>', "HubSpot")
tool("Typeform in the page", "clinic", '<div data-tf-live="01HXYZABC"></div><script src="//embed.typeform.com/next/embed.js"></script>', "Typeform")
tool("Google Forms, loaded when scrolled to", "home", '<iframe class="lazyload" src="about:blank" data-src="https://docs.google.com/forms/d/e/1FAIpQLSc/viewform?embedded=true" width="640" height="900">Loading...</iframe>', "Google Forms")
tool("Tally, loaded when scrolled to", "home", '<iframe data-tally-src="https://tally.so/embed/wA1b2c?alignLeft=1&hideTitle=1" loading="lazy" width="100%" height="284" title="Ask us"></iframe><script>var d=document,w="https://tally.so/widgets/embed.js",v=function(){"undefined"!=typeof Tally?Tally.loadEmbeds():0};v();</script>', "Tally")
tool("Wufoo", "law", '<div id="wufoo-q1w2">Fill out my <a href="https://dunnlaw.wufoo.com/forms/q1w2">online form</a>.</div><script type="text/javascript">var q1w2;(function(d,t){var s=d.createElement(t),options={"userName":"dunnlaw","formHash":"q1w2","autoResize":true};'
     "s.src=('https:'==d.location.protocol?'https://':'http://')+'secure.wufoo.com/scripts/embed/form.js';d.body.appendChild(s)})(document,'script');</script>", "Wufoo")
unseen("Elfsight widget that can be anything", "home", '<script src="https://static.elfsight.com/platform/platform.js" async></script><div class="elfsight-app-1a2b3c4d" data-elfsight-app-lazy></div>')
unseen("POWR form builder", "home", '<div class="powr-form-builder" id="a1b2_1700"></div><script src="https://www.powr.io/powr.js?platform=html"></script>')
tool("Cognito Forms", "home", '<script src="https://www.cognitoforms.com/f/seamless.js" data-key="Ab1" data-form="3"></script>', "Cognito Forms")

# ================================================================ forms that stand in the page's own code
OWN_FORM = "Your homepage has a form people can fill in"
emb("Gravity Forms with its numbered boxes", "home", """<div class='gform_wrapper gravity-theme' id='gform_wrapper_1'><form method='post' enctype='multipart/form-data' id='gform_1' action='/'><div class='gform_body'><div class='gfield'><label class='gfield_label' for='input_1_1'>Name</label>
<input name='input_1' id='input_1_1' type='text' value=''></div><div class='gfield'><label class='gfield_label' for='input_1_2'>Phone</label><input name='input_2' id='input_1_2' type='tel' value=''></div><div class='gfield'><label class='gfield_label' for='input_1_3'>How can we help?</label>
<textarea name='input_3' id='input_1_3' class='textarea small' rows='10'></textarea></div></div><div class='gform_footer'><input type='submit' id='gform_submit_button_1' class='gform_button button' value='Submit'><input type='hidden' name='gform_submit' value='1'></div></form></div>""", says={"4.2": OWN_FORM})
emb("Contact Form 7", "clinic", """<div class="wpcf7 no-js" id="wpcf7-f12-p2-o1" lang="en-US" dir="ltr"><form action="/#wpcf7-f12-p2-o1" method="post" class="wpcf7-form init" aria-label="Contact form" novalidate="novalidate"><div style="display: none;"><input type="hidden" name="_wpcf7" value="12"></div>
<p><label>Your name<br><span class="wpcf7-form-control-wrap" data-name="your-name"><input size="40" class="wpcf7-form-control" type="text" name="your-name"></span></label></p><p><label>Your email<br><input type="email" name="your-email"></label></p>
<p><label>Your message<br><textarea cols="40" rows="10" name="your-message"></textarea></label></p><p><input class="wpcf7-submit" type="submit" value="Submit"></p></form></div>""", says={"4.2": OWN_FORM})
emb("WPForms", "home", """<div class="wpforms-container" id="wpforms-55"><form id="wpforms-form-55" class="wpforms-validate wpforms-form" data-formid="55" method="post" action="/"><div class="wpforms-field-container"><div class="wpforms-field"><label class="wpforms-field-label" for="wpforms-55-field_0">Name</label>
<input type="text" id="wpforms-55-field_0" name="wpforms[fields][0]"></div><div class="wpforms-field"><label for="wpforms-55-field_1">Email</label><input type="email" id="wpforms-55-field_1" name="wpforms[fields][1]"></div><div class="wpforms-field"><label for="wpforms-55-field_2">Comment or Message</label>
<textarea id="wpforms-55-field_2" name="wpforms[fields][2]"></textarea></div></div><button type="submit" name="wpforms[submit]">Submit</button></form></div>""", says={"4.2": OWN_FORM})
emb("Shopify contact page", "home", "<p>Questions about an order? <a href='/contact'>Write to us</a>.</p>", contact="""<form method="post" action="/contact#ContactForm" id="ContactForm" accept-charset="UTF-8" class="isolate"><input type="hidden" name="form_type" value="contact"><input type="hidden" name="utf8" value="x">
<div class="field"><input class="field__input" type="text" id="ContactForm-name" name="contact[Name]" placeholder="Name"><label class="field__label" for="ContactForm-name">Name</label></div><div class="field"><input type="email" id="ContactForm-email" name="contact[email]" placeholder="Email"><label for="ContactForm-email">Email</label></div>
<div class="field"><textarea rows="10" id="ContactForm-body" name="contact[Comment]" placeholder="Comment"></textarea><label for="ContactForm-body">Comment</label></div><button type="submit" class="button">Send</button></form>""", says={"4.2": "one click"})
emb("Wix form", "home", """<form id="comp-kx1" class="yBJuM"><div id="comp-kx2"><label for="input_comp-kx2" class="Rj1">Name</label><input id="input_comp-kx2" class="KvoMHf has-custom-focus wixui-text-input__input" type="text" name="name"></div><div><label for="input_comp-kx3">Email</label><input id="input_comp-kx3" type="email" name="email"></div>
<div><label for="textarea_comp-kx4">Tell us about the job</label><textarea id="textarea_comp-kx4"></textarea></div><button aria-disabled="false" aria-label="Submit" class="wixui-button"><span>Submit</span></button></form><script defer src="https://static.parastorage.com/services/wix-thunderbolt/dist/main.js"></script>""", says={"4.2": OWN_FORM})

# ================================================================ builders that draw it afterwards
unseen("Wix page with an embedded piece of code", "home", '<div id="comp-l1" class="comp-l1 wixui-custom-embed"><wix-iframe data-has-iframe="true" data-src="https://www-voltline-com.filesusr.com/html/abc_123.html" class="KaEeLN"></wix-iframe></div>'
       '<script defer src="https://static.parastorage.com/services/wix-thunderbolt/dist/main.js"></script>')
unseen("Squarespace form block drawn after loading", "law", '<div class="sqs-block website-component-block sqs-block-website-component sqs-block-form" data-block-type="1337" data-definition-name="website.components.form" id="block-6a"><div class="sqs-block-content"><div class="form-wrapper">'
       '<div class="form-context" data-form-id="6612ab"></div></div></div></div><script crossorigin="anonymous" src="//assets.squarespace.com/universal/scripts-compressed/common-1a-min.en-US.js" defer></script>')

# ================================================================ salons
tool("Square Appointments", "salon", "<!-- Start Square Appointments Embed Code --><script src='https://square.site/appointments/buyer/widget/9h2k/LAB12.js'></script><!-- End -->", "Square")
tool("Vagaro widget", "salon", '<div id="frameTitle" class="embedded-widget-title">Book with us</div><script type="text/javascript" src="https://www.vagaro.com//resources/WidgetEmbeddedLoader/OZqsDJeSC30DpCmm?v=k3"></script>', "Vagaro")
tool("Booksy widget", "salon", '<script src="https://booksy.com/widget/code.js?id=123456&country=us&lang=en"></script>', "Booksy")
tool("Fresha behind a plain button", "salon", """<button type="button" onclick="window.open('https://www.fresha.com/book-now/salt-and-sage/all-offer?share=true')">Book now</button>""", "Fresha")
tool("Squire link drawn on a picture", "salon", '<img src="/van.webp" alt="Three chairs" usemap="#m"><map name="m"><area shape="rect" coords="0,0,300,200" href="https://getsquire.com/booking/book/salt-and-sage" alt="Book now"></map>', "Squire")
tool("Mindbody classes", "salon", '<healcode-widget data-type="appointments" data-widget-partner="object" data-widget-id="a1229" data-widget-version="1"></healcode-widget><script src="https://widgets.mindbodyonline.com/javascripts/healcode.js" type="text/javascript"></script>', "Mindbody")

# ================================================================ restaurants
tool("OpenTable widget", "restaurant", "<script type='text/javascript' src='//www.opentable.com/widget/reservation/loader?rid=12345&type=standard&theme=standard&iframe=true&domain=com&lang=en-US&newtab=false'></script>", "OpenTable")
tool("Resy button", "restaurant", '<div id="resyButton-1"></div><script src="https://widgets.resy.com/embed.js"></script><script>resyWidget.addButton(document.getElementById("resyButton-1"), {"venueId":1234,"apiKey":"x","replace":true});</script>', "Resy")
tool("Tock, loaded by a small program", "restaurant", '<div id="Tock_widget_container" data-tock-display-mode="Button"></div><script>!function(t,o,c,k){if(!t.tock){var e=t.tock=function(){};var i=o.createElement(c);i.src=k;o.head.appendChild(i)}}(window,document,"script","https://www.exploretock.com/tock.js");tock("init","trattorianonna");</script>', "Tock")
tool("Toast tables link", "restaurant", '<a class="btn" href="https://tables.toasttab.com/restaurants/4f1/findTime">Reserve a table</a>', "Toast")

# ================================================================ clinics and law offices
tool("Zocdoc button", "clinic", '<a href="https://www.zocdoc.com/practice/lakeside-family-dental-1234?lock=true&referrerType=widget" class="zd-plugin" data-type="book-button" data-practice-id="1234" title="Zocdoc Online Doctor Appointments"><img src="/van.webp" alt="Book with Zocdoc"></a>', "Zocdoc")
tool("LocalMed opened by a link's own program", "clinic", """<a href="#" onclick="window.open('https://www.localmed.com/widgets/9f2-4c1/','lm','width=600');return false;">Request an appointment</a>""", "LocalMed")

tool("Google Calendar appointment page in a frame", "law", '<!-- Google Calendar Appointment Scheduling begin --><iframe src="https://calendar.google.com/calendar/appointments/schedules/AcZssZ0x?gv=true" style="border: 0" width="100%" height="600" frameborder="0"></iframe>', "Google Calendar")
tool("Microsoft Bookings page in a frame", "clinic", '<iframe src="https://outlook.office365.com/owa/calendar/LakesideDental@lakesidefamilydental.com/bookings/" width="100%" height="900" scrolling="yes" style="border:0"></iframe>', "Microsoft Bookings")
unseen("a program from a chat company nobody has heard of", "clinic", '<script async src="https://widget.smilechatters.example/v2/load.js" data-practice="77"></script>')

# ================================================================ nothing there: the fault stays a fault
emb("no form: only statistics, fonts, a slider and a review badge", "home", '<p>Call us any weekday.</p><script async src="https://www.googletagmanager.com/gtag/js?id=G-1"></script><script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments)}gtag("config","G-1",{linker:{domains:["calendly.com"]}});</script>'
    '<script src="https://cdn.jsdelivr.net/npm/swiper@11/swiper-bundle.min.js" defer></script><script defer src="https://cdn.trustindex.io/loader.js?a1"></script><script>!function(f,b,e,v){var t=b.createElement(e);t.src=v;b.head.appendChild(t)}(window,document,"script","https://connect.facebook.net/en_US/fbevents.js");</script>',
    faults={"4.2"}, says={"4.2": "MAJOR.*found no form"})

EMBEDS = SITES[_FROM:]
del SITES[_FROM:]
