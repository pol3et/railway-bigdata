"""Temporary D port for synthetic unrotated fixtures only; remove after D merge."""
class Geometry:
    width=600
    height=800
    rotation=0
    def box(self, values, origin):
        assert origin=='TOPLEFT'
        return values,[values[0]/600,values[1]/800,values[2]/600,values[3]/800]

def geometry(page):
    assert page.rotation==0 and tuple(page.cropbox)==(0,0,600,800)
    return Geometry()
