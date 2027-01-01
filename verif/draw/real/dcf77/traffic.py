"""Three minutes that follow each other, in winter time, with their free bits. All from the bytes of the draw."""
import datetime as dt

from drawn import Fields

bits = Fields("dcf77")
START = dt.datetime(2027, 1, 1) + dt.timedelta(days=bits.take(6), minutes=bits.take(16) % 1440)      # before the end of March
MINUTES = [(START + dt.timedelta(minutes=k), bits.take(14), bits.take(1)) for k in range(3)]         # time, bits 1 to 14, bit 15
