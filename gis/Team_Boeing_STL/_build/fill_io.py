"""Decode a browser fill pass into a GeoTIFF (1 = not vegetation on imagery, inside a pocket enclosed by the airfield
surfaces, connected to them). usage: fill_io.py ICAO OUT.tif"""
import sys, json, base64, gzip, numpy as np, rasterio
from rasterio.transform import from_origin
icao, out = sys.argv[1], sys.argv[2]
s = json.load(open(f'/home/claude/qa/{icao}_fill_grid.json'))
raw = gzip.decompress(base64.b64decode(open(f'/home/claude/qa/{icao}_fill.b64').read().strip()))
m = np.unpackbits(np.frombuffer(raw, np.uint8), bitorder='little')[: s['nx'] * s['ny']].reshape(s['ny'], s['nx']).astype(np.uint8)
with rasterio.open(out, 'w', driver='GTiff', height=m.shape[0], width=m.shape[1], count=1, dtype='uint8', crs='EPSG:4326',
                   transform=from_origin(s['lon0'], s['lat0'], s['dlon'], s['dlat']), compress='deflate', nbits=1) as d:
    d.write(m, 1)
    d.update_tags(source='Esri World Imagery z18, 9-sample cells, 3x3 majority; class = not vegetation and (bright, sat < 0.30 or grey, sat < 0.14)',
                  meaning='1 = paved-looking, inside a pocket enclosed by the airfield surfaces (closing 100 m), outside buildings, touching the surfaces')
print(icao, m.shape, int(m.sum()))
