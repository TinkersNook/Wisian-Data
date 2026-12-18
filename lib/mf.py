import struct, math, sys, mmap
class R:
    def __init__(s,b,p=0): s.b=b; s.p=p
    def u8(s): v=s.b[s.p]; s.p+=1; return v
    def i16(s): v=struct.unpack_from('>h',s.b,s.p)[0]; s.p+=2; return v
    def i32(s): v=struct.unpack_from('>i',s.b,s.p)[0]; s.p+=4; return v
    def i64(s): v=struct.unpack_from('>q',s.b,s.p)[0]; s.p+=8; return v
    def vu(s):
        v=0; sh=0
        while True:
            c=s.u8(); 
            if c&0x80: v|=(c&0x7f)<<sh; sh+=7
            else: return v|(c<<sh)
    def vs(s):
        c=s.u8(); v=0; sh=0
        while c&0x80: v|=(c&0x7f)<<sh; sh+=7; c=s.u8()
        v|=(c&0x3f)<<sh
        return -v if c&0x40 else v
    def tags(s,table,n):
        out=[]
        ids=[s.vu() for _ in range(n)]
        for i in ids:
            t=table[i]
            if '=%' in t:
                k,v=t.split('=',1)
                c=v[1]
                if c=='b': val=str(s.u8())
                elif c=='i': val=str(s.i32())
                elif c=='h': val=str(s.i16())
                elif c=='f': s.p+=4; val='f'
                elif c=='s': val=s.st()
                else: val=v
                t=k+'='+val
            out.append(t)
        return out
    def st(s): n=s.vu(); v=s.b[s.p:s.p+n].decode('utf8','replace'); s.p+=n; return v
def tx(lon,z): return int((lon+180)/360*(1<<z))
def ty(lat,z):
    r=math.radians(lat); return int((1-math.log(math.tan(r)+1/math.cos(r))/math.pi)/2*(1<<z))
class Map:
    def __init__(s,path):
        f=open(path,'rb'); s.b=mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ); r=R(s.b,20); r.i32(); s.ver=r.i32(); r.i64(); r.i64()
        s.bb=[r.i32()/1e6 for _ in range(4)]; r.i16(); r.st(); fl=r.u8()
        s.debug=bool(fl&0x80)
        if fl&0x40: r.i32(); r.i32()
        if fl&0x20: r.u8()
        if fl&0x10: r.st()
        if fl&0x08: r.st()
        if fl&0x04: r.st()
        s.ptags=[r.st() for _ in range(r.i16())]; s.wtags=[r.st() for _ in range(r.i16())]
        s.iv=[]
        for _ in range(r.u8()): s.iv.append((r.u8(),r.u8(),r.u8(),r.i64(),r.i64()))
    def tile(s,x,y,z):
        iv=[i for i in s.iv if i[0]==z][0]; base,mn,mx,off,size=iv
        x0=tx(s.bb[1],base); x1=tx(s.bb[3],base); y0=ty(s.bb[2],base); y1=ty(s.bb[0],base)
        if x<x0 or x>x1 or y<y0 or y>y1: return [],[]   # outside the map's own tiles
        w=x1-x0+1; idx=(y-y0)*w+(x-x0)
        p=off+(16 if s.debug else 0)+idx*5
        v=int.from_bytes(s.b[p:p+5],'big')&0x7fffffffff
        r=R(s.b,off+v)
        if s.debug: r.p+=32
        zt=[(r.vu(),r.vu()) for _ in range(mx-mn+1)]
        first=r.vu(); start=r.p
        npoi=sum(a for a,b in zt); nway=sum(b for a,b in zt)
        lat0=math.degrees(math.atan(math.sinh(math.pi*(1-2*y/(1<<base)))))
        lon0=x/(1<<base)*360-180
        pois=[]
        for _ in range(npoi):
            if s.debug: r.p+=32
            la=r.vs(); lo=r.vs(); sp=r.u8(); tags=r.tags(s.ptags,sp&15); f=r.u8(); name=r.st() if f&0x80 else None
            if f&0x40: r.st()
            if f&0x20: r.vs()
            pois.append((lat0+la/1e6,lon0+lo/1e6,tags,name))
        ways=[]
        r.p=start+first
        for _ in range(nway):
            if s.debug: r.p+=32
            sz=r.vu(); end=r.p+sz; r.p+=2; sp=r.u8(); tags=r.tags(s.wtags,sp&15); f=r.u8()
            name=r.st() if f&0x80 else None
            if f&0x40: r.st()
            if f&0x20: r.st()
            if f&0x10: r.vs(); r.vs()
            nb=r.vu() if f&0x08 else 1; lines=[]
            for _ in range(nb):
                for _ in range(r.vu()):
                    n=r.vu(); la=lat0*1e6+r.vs(); lo=lon0*1e6+r.vs(); pts=[(la/1e6,lo/1e6)]
                    if f&0x04:
                        dl=dlo=0
                        for _ in range(n-1):
                            dl+=r.vs(); dlo+=r.vs(); la+=dl; lo+=dlo; pts.append((la/1e6,lo/1e6))
                    else:
                        for _ in range(n-1): la+=r.vs(); lo+=r.vs(); pts.append((la/1e6,lo/1e6))
                    lines.append(pts)
            r.p=end
            ways.append((tags,name,lines))
        return pois,ways
