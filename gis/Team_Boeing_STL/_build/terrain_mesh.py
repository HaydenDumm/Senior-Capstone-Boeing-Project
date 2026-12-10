"""Terrain sampling and draping shared by the prepare_* scripts. Needs QGIS Python (GDAL, NumPy, Shapely, pyproj).

Coordinates are Blender-local metres: X = easting - origin_easting, Y = northing - origin_northing,
Z = elevation - origin_elevation. The mesh is the 20 m grid written by prepare_terrain.py, split into two
triangles per square (top-left, bottom-left, bottom-right / top-left, bottom-right, top-right).
"""
import functools
import json
import math

import numpy as np
import shapely
from osgeo import ogr
from pyproj import Transformer
from shapely.geometry import box, shape
from shapely.ops import transform

ogr.UseExceptions()
SPACING = 20


@functools.lru_cache(maxsize=None)
def transformer(source, target):
    return Transformer.from_crs(source, target, always_xy=True)


class TerrainMesh:
    def __init__(self, airfield):
        self.meta = json.loads(airfield.working("terrain_metadata.json").read_text(encoding="utf-8"))
        self.origin = np.array([self.meta["origin_easting"], self.meta["origin_northing"]])
        with np.load(airfield.working("mesh_triangles.npz")) as data:
            vertices = data["vertices"].astype(float)
            faces = data["triangles"]
        self.n = int(round(math.sqrt(len(vertices))))
        self.grid = vertices.reshape(self.n, self.n, 3)
        self.triangles = vertices[faces].reshape(self.n-1, self.n-1, 2, 3, 3)
        # Slight inset keeps every clipped coordinate strictly inside the mesh.
        self.domain = box(vertices[:,0].min()+0.01, vertices[:,1].min()+0.01,
                          vertices[:,0].max()-0.01, vertices[:,1].max()-0.01)

    def local(self, geom, source_crs=4326):
        projected = transform(transformer(source_crs, 32615).transform, geom)
        return transform(lambda x,y,z=None:(np.asarray(x)-self.origin[0],np.asarray(y)-self.origin[1]), projected)

    def to_wgs84(self, geom):
        return transform(transformer(32615, 4326).transform, transform(
            lambda x,y,z=None:(np.asarray(x)+self.origin[0],np.asarray(y)+self.origin[1]), geom))

    def features(self, path, root, repair=False):
        """Yield ({source_file, source_fid, attributes}, local geometry) for every feature; nothing if the file is missing.
        Features without geometry are skipped; an invalid geometry raises, or with repair=True is made valid."""
        if not path.exists():
            return
        ds = ogr.Open(str(path), 0)
        layer = ds.GetLayer()
        crs = layer.GetSpatialRef().ExportToWkt()
        for feature in layer:
            attrs = {field.GetName():feature.GetField(field.GetName()) for field in layer.schema}
            if feature.GetGeometryRef() is None:
                continue
            geom = shape(json.loads(feature.GetGeometryRef().ExportToJson()))
            if not geom.is_valid:
                if not repair:
                    raise ValueError(f"Invalid GIS feature {path.name} {feature.GetFID()}")
                geom = shapely.make_valid(geom)
            yield ({"source_file":str(path.relative_to(root)),"source_fid":feature.GetFID(),"attributes":attrs},
                   self.local(geom, crs))

    def elevation(self, x, y):
        grid = self.grid
        col = (np.asarray(x)-grid[0,0,0])/SPACING
        row = (grid[0,0,1]-np.asarray(y))/SPACING
        if np.any((col<0)|(row<0)|(col>self.n-1)|(row>self.n-1)):
            raise ValueError("Coordinate outside Blender terrain")
        c,r = np.minimum(col.astype(int),self.n-2),np.minimum(row.astype(int),self.n-2)
        u,v = col-c,row-r
        tl,bl,br,tr = grid[r,c,2],grid[r+1,c,2],grid[r+1,c+1,2],grid[r,c+1,2]
        return np.where(v>=u,tl+(br-bl)*u+(bl-tl)*v,tl+(tr-tl)*u+(br-tr)*v)

    def drape(self, poly, lift):
        """Cut a polygon by the terrain triangles so the surface follows the mesh exactly, lifted by `lift` metres."""
        grid = self.grid
        x0,y0,x1,y1 = poly.bounds
        c0=max(0,int(math.floor((x0-grid[0,0,0])/SPACING)))
        c1=min(self.n-1,int(math.floor((x1-grid[0,0,0])/SPACING))+1)
        r0=max(0,int(math.floor((grid[0,0,1]-y1)/SPACING)))
        r1=min(self.n-1,int(math.floor((grid[0,0,1]-y0)/SPACING))+1)
        source=self.triangles[r0:r1,c0:c1].reshape(-1,3,3)
        pieces=shapely.intersection(shapely.polygons(source[:,:,:2]),poly)
        output_vertices,output_faces=[],[]
        for tri,piece in zip(source,pieces):
            if piece.is_empty:
                continue
            a,b,c=tri
            inverse=np.linalg.inv(np.column_stack((b[:2]-a[:2],c[:2]-a[:2])))
            for part in polygon_parts(piece):
                for fragment in shapely.constrained_delaunay_triangles(part).geoms:
                    xy=np.asarray(fragment.exterior.coords)[:3,:2]
                    if np.linalg.det(np.array([xy[1]-xy[0],xy[2]-xy[0]]))<0:
                        xy=xy[::-1]
                    weights=(xy-a[:2])@inverse.T
                    z=a[2]+weights[:,0]*(b[2]-a[2])+weights[:,1]*(c[2]-a[2])+lift
                    start=len(output_vertices)
                    output_vertices.extend(np.column_stack((xy,z)).tolist())
                    output_faces.append([start,start+1,start+2])
        result=np.asarray(output_vertices)
        assert len(result)>0, "Empty draped geometry"
        points=result[np.asarray(output_faces),:2]
        ab,ac=points[:,1]-points[:,0],points[:,2]-points[:,0]
        area=float(np.sum(np.abs(ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0]))/2)
        assert abs(area-poly.area)/poly.area<1e-5, (area,poly.area)
        assert np.allclose(result[:,2],self.elevation(result[:,0],result[:,1])+lift,atol=1e-5)
        return {"vertices":output_vertices,"faces":output_faces,"area_m2":poly.area}

    def densify(self, line, lift, step=10):
        coords=np.asarray(line.coords)[:,:2]
        points=[]
        for start,end in zip(coords,coords[1:]):
            n=max(1,int(np.ceil(np.linalg.norm(end-start)/step)))
            points.extend(start+(end-start)*t for t in np.arange(n)/n)
        points.append(coords[-1])
        xy=np.asarray(points)
        return np.column_stack((xy,self.elevation(xy[:,0],xy[:,1])+lift)).tolist()


def polygon_parts(geom, min_area=1e-8):
    if geom.geom_type == "Polygon":
        return [geom] if geom.area > min_area else []
    return [part for child in getattr(geom,"geoms",[]) for part in polygon_parts(child, min_area)]


def line_parts(geom):
    if geom.geom_type in ("LineString","LinearRing"):
        return [geom] if geom.length > 1e-6 else []
    return [part for child in getattr(geom,"geoms",[]) for part in line_parts(child)]
