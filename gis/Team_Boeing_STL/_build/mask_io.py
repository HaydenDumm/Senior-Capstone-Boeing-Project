"""Decode browser mask (gzip+base64 bitpacked, LSB-first) into a GeoTIFF in EPSG:4326."""
import sys, json, base64, gzip, numpy as np, rasterio
from rasterio.transform import from_origin

def load(icao):
    s = json.load(open(f'/home/claude/qa/{icao}_grid.json'))
    raw = gzip.decompress(base64.b64decode(open(f'/home/claude/qa/{icao}_mask.b64').read().strip()))
    bits = np.unpackbits(np.frombuffer(raw, np.uint8), bitorder='little')[: s['nx'] * s['ny']]
    m = bits.reshape(s['ny'], s['nx']).astype(np.uint8)
    tr = from_origin(s['lon0'], s['lat0'], s['dlon'], s['dlat'])
    return m, tr, s

def save(icao, out):
    m, tr, s = load(icao)
    with rasterio.open(out, 'w', driver='GTiff', height=m.shape[0], width=m.shape[1], count=1, dtype='uint8', crs='EPSG:4326',
                       transform=tr, compress='deflate', nbits=1) as d:
        d.write(m, 1)
        d.update_tags(source='Esri World Imagery z18, tone classifier (non-vegetated, low saturation); 1=paved, 0=unpaved or outside classified zone',
                      cell_m='2', classified_zone='45 m around runway/shoulder/taxiway-draft/apron surfaces, minus their 2 m interior and OSM buildings')
    return m

if __name__ == '__main__':
    m = save(sys.argv[1], sys.argv[2]); print(sys.argv[1], m.shape, int(m.sum()))
