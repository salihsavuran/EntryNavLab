"""Original drawing code based on the owner's ID4 menu and version photos."""
from datetime import datetime
from functools import lru_cache
from math import exp, sin, cos, radians
from PIL import Image, ImageDraw, ImageFont, ImageFilter

MENU = ("Multimedia", "Radio", "Telefon", "Kontakte", "ConnectedDrive",
        "Fahrzeuginfo", "Einstellungen")
FONT = "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf"
SYMBOL = "/usr/share/fonts/gdouros-symbola/Symbola.ttf"


@lru_cache
def font(size, symbol=False):
    return ImageFont.truetype(SYMBOL if symbol else FONT, size)


@lru_cache
def backdrop():
    im = Image.new("RGB", (900, 520))
    pixels = im.load()
    for y in range(520):
        for x in range(900):
            v = exp(-((x-140)/235)**2-((y-310)/200)**2)
            w = exp(-((x-700)/500)**2-((y-475)/130)**2)
            k = 1-y/520
            pixels[x,y] = (int(8+23*k+30*v+23*w), int(14+32*k+61*v+28*w),
                           int(24+49*k+99*v+37*w))
    d = ImageDraw.Draw(im, "RGBA")
    for i in range(28):
        r = 104 + 12*i
        d.arc((113-r,283-r,113+r,283+r), 24, 242, (168,213,255,max(9,65-i*3)), 1)
    for i in range(15):
        d.arc((-155, 175+i*14, 182, 365+i*14), 180, 277, (190,224,255,90), 2)
    d.polygon([(0,0),(90,0),(167,249),(0,281)], fill=(2,7,17,100))
    d.line([(90,0),(166,250)],fill=(200,230,255,170),width=2)
    return im


def rule(im, x, y, length, strength=1):
    d = ImageDraw.Draw(im, "RGBA")
    for i in range(length):
        t = sin(3.14159*i/length)**0.7
        a = int(245*t*strength)
        d.line((x+i,y-4,x+i,y+4), (160,210,255,a//7))
        d.line((x+i,y,x+i,y+1), (228,246,255,a))


def ribbon(im, x, y):
    glow = Image.new("RGBA", im.size)
    ImageDraw.Draw(glow).rectangle((x+44,y-14,RIGHT,y+18), "#ff3000")
    glow = glow.filter(ImageFilter.GaussianBlur(17))
    im.paste(glow, mask=glow.getchannel("A"))
    d = ImageDraw.Draw(im)
    for i in range(51):
        t = i/50
        g = int(10+60*exp(-((t-.05)/.12)**2)+100*exp(-((t-.96)/.16)**2))
        d.line((x+int(43*(1-abs(2*t-1))),y-25+i,RIGHT+4-int(t*6),y-25+i),
               (int(176+70*abs(2*t-1)),g,15))
    rule(im,x-10,y-25,RIGHT-x+20)
    d.line((x,y+25,RIGHT,y+25), "#ffb27b", 3)
    rule(im,x,y+24,RIGHT-x+12)


def dial(im, index):
    d = ImageDraw.Draw(im)
    for r, color in [(103,"#0a111c"),(100,"#a4bacd"),(98,"#122337"),(93,"#e2edf8"),
                     (90,"#3d4d62"),(86,"#141d2a"),(80,"#98a8bb"),(78,"#1b2431")]:
        d.ellipse((137-r,282-r,137+r,282+r),fill=color)
    for r in range(76,0,-1):
        d.ellipse((137-r,282-r,137+r,282+r),fill=(22+r//4,30+r//4,43+r//4))
    for r in (82,88,96,101):
        for a in range(360):
            v = int(125+110*cos(radians(a*3+80)))
            d.arc((137-r,282-r,137+r,282+r),a,a+2,(v,min(255,v+12),min(255,v+24)),2)
    d.arc((47,192,227,372), 29, 122, "#e73712", 6)
    d.arc((47,192,227,372), 195, 278, "#ffffff", 4)
    if index == 0:
        d.ellipse((89,237,157,305),outline="white",width=6)
        d.ellipse((113,261,133,281),outline="white",width=4)
        d.polygon([(135,276),(181,258),(181,305),(175,305),(175,272),(141,285),(141,319),(135,319)],fill="white")
        for x,y in [(128,319),(168,305)]:
            d.ellipse((x-12,y-8,x+12,y+8),fill="white")
    else:
        d.text((137,280), ("","📻","☎","☷","◎","ⓘ","⚙")[index],
               font=font(78,True),anchor="mm",fill="white")


SIZE = (800, 480)
MENU_X, FIRST_Y, STEP, RIGHT = 256, 96, 48, 696
VERSION_X, VERSION_VALUE_X = 202, 410


def render(s, *, clock=None, labels=MENU, guides=False, icon=None, background=None):
    """Render a CID frame. Label overrides affect the preview only."""
    if len(labels) != len(MENU):
        raise ValueError("Expected seven menu labels")

    if not s.ignition:
        return Image.new("RGB", SIZE, "black")
    im = backdrop().resize(SIZE, Image.Resampling.LANCZOS)
    if background is not None:
        if background.size != SIZE:
            raise ValueError("Background must be 800x480")
        im.paste(background, (0,0), background)
    d = ImageDraw.Draw(im)

    def text(x,y,value,size=34):
        d.text((x+2,y+2),value,font=font(size),anchor="lm",fill="#020510")
        d.text((x,y),value,font=font(size),anchor="lm",fill="#f7fbff")

    version = s.page and s.menu == 6
    title = "Software Update" if version else MENU[s.menu] if s.page else "Hauptmenü"
    if version:
        d.text((126, 28), "⚙", font=font(43, True), anchor="mm", fill="white")
    else:
        d.rounded_rectangle((117,15,155,41),radius=3,outline="white",width=3)
        for y in (22,28,34):
            d.line((133,y,149,y),"white",2)
        d.ellipse((111,22,126,37),fill="#172337",outline="white",width=3)
        text(399 if s.page else 354,28,clock or datetime.now().strftime("%H:%M"),25)
        shift = 55 if s.page else 0
        for i in range(4):
            d.rectangle((468+shift+i*8,36-i*5,472+shift+i*8,40),"#ffffff" if s.phone else "#738298")
        d.line([(u+shift,v) for u,v in [(506,22),(521,36),(512,42),(512,14),(521,21),(506,36)]],
               "#ffffff" if s.phone else "#738298",3)
    text(172,27,title,31 if not s.page else 26)
    rule(im,110,54,626)
    if not s.page:
        rows = labels
        selected = s.menu
    else:
        elapsed = f"{s.position//60:02}:{s.position%60:02}"
        rows = (
            ("Wiedergabe" if s.play else "Pause" if s.phone else "Keine Quelle",
             "Bluetooth-Audio", f"Lautstärke     {s.volume} / 10", elapsed+"   /   03:00",
             "Drücken für Play / Pause" if s.phone else "Telefon verbinden"),
            ("FM", "Kein Empfang", "Offline-Simulation"),
            ("Testtelefon", "Verbunden" if s.phone else "Nicht verbunden",
             "Drücken zum Trennen" if s.phone else "Drücken zum Verbinden"),
            ("Telefonbuch", "Keine Kontakte"),
            ("ConnectedDrive", "Offline-Simulation"),
            ("Fahrzeugstatus", f"{s.speed} km/h", f"{s.rpm} U/min", "Drücken für Stand / Fahrt"),
            ("Telefon:     TV-110.005.011", "Media:       MV-110.005.011",
             "Erw.:          HV-130.017.021", "Weitere Infos und Lizenzen:", "www.bmw.com/update")
        )[s.menu]
        selected = 0
    x = VERSION_X if version else MENU_X
    y0, step = (150, 53) if version else (FIRST_Y, STEP)
    y = y0+selected*step
    for i in range(3 if version else len(rows)):
        rule(im,x-20,y0+i*step+step//2,RIGHT-x+14,.86)
    ribbon(im, x-53, y)
    cx, cy = (106, 238) if version else (86, 259)
    points = [(cx,cy),(x-54,y+23),(x+50,y+23)]
    d.line(points, "#fc4e22",6)
    d.line(points, "#fff5eb",3)
    disc = Image.new("RGBA",(246,390))
    dial(disc,s.menu)
    disc = disc.crop((32,177,242,387)).resize((126,126),Image.Resampling.LANCZOS)
    im.paste(disc,(cx-63,cy-63),disc)
    if icon is not None and not version:
        icon = icon.copy()
        icon.thumbnail((78,78), Image.Resampling.LANCZOS)
        d.ellipse((cx-45,cy-45,cx+45,cy+45),fill="#242f40")
        im.paste(icon,(cx-icon.width//2,cy-icon.height//2),icon)
    if version:
        d.ellipse((62,194,150,282),fill="#242f40")
        d.polygon([(76,238),(97,227),(97,249)],fill="white")
        d.polygon([(136,238),(115,227),(115,249)],fill="white")
        text(x,96,"Fzg. ID:",30)
        text(VERSION_VALUE_X,96,"—",30)
        for i,(name,value) in enumerate(zip(("Telefon:", "Media:", "Erw."),
                ("TV-110.005.011", "MV-110.005.011", "HV-130.017.021"))):
            text(x,y0+i*step,name,30)
            text(VERSION_VALUE_X,y0+i*step,value,30)
        text(x,309,"Weitere Infos und Lizenzen:",29)
        text(x,360,"www.bmw.com/update",29)
        d.line((723,70,744,365),"#9aa7bc",4)
        d.ellipse((704,191,761,248),fill="#36465b",outline="white",width=2)
        text(711,220,"OPT",18)
    else:
        for i,row in enumerate(rows):
            size = 31 if not s.page else 29
            while font(size).getlength(row) > RIGHT-x and size > 22:
                size -= 1
            if font(size).getlength(row) > RIGHT-x:
                raise ValueError(f"Label exceeds {RIGHT-x} px at minimum font size: {row}")
            text(x,y0+i*step,row,size)
    if guides:
        for col in ([VERSION_X,VERSION_VALUE_X,RIGHT] if version else [MENU_X,RIGHT]):
            d.line((col,0,col,479),"#44fbd3")
        for i in range(3 if version else 7):
            d.line((x-20,y0+i*step,RIGHT,y0+i*step),"#44fbd3")
    return im
