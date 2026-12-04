"""Human-annotated planar photogrammetry. Pure geometry; no model or ground truth.

Estimates are conditional on a pinhole approximation and declared coplanarity.
Straight-edge checks detect some distortion, not a full lens calibration.
"""
import math
from decimal import Decimal
from typing import Annotated, Literal
from pydantic import Field
from .packet import Record, ScaleAnchor, Room, ReviewEntry, finalize_packet

Coordinate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Point = tuple[Coordinate, Coordinate]


class Target(Record):
    kind: Literal['book', 'floor', 'wall', 'shelving']
    ref_id: str = Field(min_length=1, max_length=100)
    points: list[Point] = Field(min_length=3, max_length=100)


class Plane(Record):
    id: str = Field(min_length=1, max_length=100)
    anchor: ScaleAnchor
    coplanar_note: str = Field(min_length=10, max_length=2000)
    straight_lines: list[list[Point]] = Field(min_length=3, max_length=20)
    targets: list[Target] = Field(min_length=1, max_length=200)


class PlanarRequest(Record):
    expected_revision: int = Field(strict=True, ge=0)
    planes: list[Plane] = Field(default_factory=list, max_length=100)
    # Wall IDs in floor polygon edge order. No missing wall is inferred.
    wall_order: list[str] = Field(default_factory=list, max_length=100)
    complete_floor_boundary: bool = False
    complete_shelving_coverage: bool = False
    confirm_book_frame_links: bool = False


def cross(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def distance(a,b):
    return math.hypot(a[0]-b[0],a[1]-b[1])


def polygon_area(points):
    if len(points) < 3 or any(distance(a,b) < 1e-9 for a,b in zip(points,points[1:]+points[:1])):
        raise ValueError('Degenerate polygon')
    n=len(points)
    for i in range(n):
        a,b=points[i],points[(i+1)%n]
        for j in range(i+1,n):
            if j == (i+1)%n or (j+1)%n == i: continue
            c,d=points[j],points[(j+1)%n]
            if cross(a,b,c)*cross(a,b,d) <= 0 and cross(c,d,a)*cross(c,d,b) <= 0:
                # Ignore disjoint collinear segments; reject intersections/touches.
                if max(min(a[0],b[0]),min(c[0],d[0])) <= min(max(a[0],b[0]),max(c[0],d[0]))+1e-12 and max(min(a[1],b[1]),min(c[1],d[1])) <= min(max(a[1],b[1]),max(c[1],d[1]))+1e-12:
                    raise ValueError('Self-intersecting polygon')
    area=abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(points,points[1:]+points[:1])))/2
    if area < 1e-10: raise ValueError('Zero-area polygon')
    return area


def homography(corners, width, height):
    if len(corners)!=4: raise ValueError('Four ordered reference corners required')
    matrix=[]
    for (x,y),(u,v) in zip(corners,[(0,0),(width,0),(width,height),(0,height)]):
        matrix += [[x,y,1,0,0,0,-u*x,-u*y,u],[0,0,0,x,y,1,-v*x,-v*y,v]]
    for col in range(8):
        pivot=max(range(col,8),key=lambda r:abs(matrix[r][col]))
        if abs(matrix[pivot][col]) < 1e-12: raise ValueError('Singular reference geometry')
        matrix[col],matrix[pivot]=matrix[pivot],matrix[col]
        scale=matrix[col][col];matrix[col]=[v/scale for v in matrix[col]]
        for row in range(8):
            if row!=col:
                scale=matrix[row][col];matrix[row]=[a-scale*b for a,b in zip(matrix[row],matrix[col])]
    return [matrix[i][8] for i in range(8)]+[1.0]


def project(h, point):
    x,y=point; denominator=h[6]*x+h[7]*y+h[8]
    if abs(denominator)<1e-9: raise ValueError('Point lies near projective horizon')
    return ((h[0]*x+h[1]*y+h[2])/denominator,(h[3]*x+h[4]*y+h[5])/denominator)


def rectangle_sides(points):
    if len(points)!=4: return None
    vectors=[(b[0]-a[0],b[1]-a[1]) for a,b in zip(points,points[1:]+points[:1])]
    sizes=[math.hypot(*v) for v in vectors]
    if min(sizes)<1e-8:return None
    if any(abs(vectors[i][0]*vectors[(i+1)%4][0]+vectors[i][1]*vectors[(i+1)%4][1])/(sizes[i]*sizes[(i+1)%4])>.05 for i in range(4)):return None
    if any(abs(sizes[i]-sizes[i+2])/max(sizes[i],sizes[i+2])>.05 for i in range(2)):return None
    return ((sizes[0]+sizes[2])/2,(sizes[1]+sizes[3])/2)


def edge_checks(lines, size):
    checks=[];all_points=[]
    def add(label,value,limit,minimum):
        passed=value>=limit if minimum else value<=limit
        checks.append({'check':label,'value':value,'threshold':limit,'passed':passed,
                       'message':f'{label}: {value:.3f}; required {">=" if minimum else "<="} {limit:.3f}.'})
    for index,line in enumerate(lines,1):
        add(f'Edge {index} sampled points',len(line),5,True)
        if len(line)<2:continue
        pixels=[(x*size[0],y*size[1]) for x,y in line]
        length=distance(pixels[0],pixels[-1]);all_points.extend(line)
        add(f'Edge {index} length px',length,.2*min(size),True)
        if length:
            add(f'Edge {index} straightness residual px',max([abs(cross(pixels[0],pixels[-1],p))/length for p in pixels[1:-1]] or [0]),1,False)
    if all_points:
        add('Combined horizontal coverage',max(x for x,y in all_points)-min(x for x,y in all_points),.4,True)
        add('Combined vertical coverage',max(y for x,y in all_points)-min(y for x,y in all_points),.4,True)
    return checks


def spine_checks(plane, size):
    errors=[]
    try:
        h=homography(plane.anchor.corners,float(plane.anchor.width_m),float(plane.anchor.height_m))
        for target in plane.targets:
            if target.kind!='book':continue
            label=f'Spine {target.ref_id}'
            points=[project(h,p) for p in target.points]
            try:polygon_area(points)
            except ValueError as error:
                errors.append(f'{label}: {error}; redo corners TOP-LEFT, TOP-RIGHT, BOTTOM-RIGHT, BOTTOM-LEFT.');continue
            if len(points)!=4:
                errors.append(f'{label}: needs four corners.');continue
            vectors=[(b[0]-a[0],b[1]-a[1]) for a,b in zip(points,points[1:]+points[:1])]
            lengths=[math.hypot(*v) for v in vectors]
            if min(lengths)<=1e-8:continue
            angle=max(abs(vectors[i][0]*vectors[(i+1)%4][0]+vectors[i][1]*vectors[(i+1)%4][1])/(lengths[i]*lengths[(i+1)%4]) for i in range(4))
            opposite=max(abs(lengths[i]-lengths[i+2])/max(lengths[i],lengths[i+2]) for i in range(2))
            if angle>.05 or opposite>.05:
                errors.append(f'{label}: rectangle angle residual {angle:.4f}, opposite-side relative difference {opposite:.4f}; each required <=0.0500. Redo this spine boundary; if accurate marks still fail, the frame does not support this planar estimate.')
    except ValueError as error:errors.append('Reference geometry: '+str(error))
    return errors


def straight_residual(lines, size):
    failures=[c['message'] for c in edge_checks(lines,size) if not c['passed']]
    if failures:raise ValueError('Redo indicated edge groups. '+' '.join(failures))
    errors=[]; all_points=[]
    for line in lines:
        if len(line)<5:raise ValueError('Each independent straight edge needs five sampled points')
        points=[(x*size[0],y*size[1]) for x,y in line]
        a,b=points[0],points[-1];length=distance(a,b)
        if length < 0.2*min(size):raise ValueError('Straight edge too short for a distortion check')
        errors.extend(abs(cross(a,b,p))/length for p in points[1:-1]);all_points.extend(line)
    if max(x for x,y in all_points)-min(x for x,y in all_points)<.4 or max(y for x,y in all_points)-min(y for x,y in all_points)<.4:
        raise ValueError('Straight-edge checks must cover the target image region')
    error=max(errors)
    if error>1:raise ValueError('Straight-edge residual exceeds one pixel; lens distortion or annotation requires correction')
    return error


def union_rectangles(rectangles):
    xs=sorted({x for a,b,c,d in rectangles for x in (a,c)})
    total=0.
    for left,right in zip(xs,xs[1:]):
        mid=(left+right)/2
        intervals=sorted((b,d) for a,b,c,d in rectangles if a<=mid<=c)
        end=None;covered=0
        for lo,hi in intervals:
            covered+=max(0,hi-max(lo,end if end is not None else lo));end=max(hi,end if end is not None else hi)
        total+=(right-left)*covered
    return total


def number(value):
    if not math.isfinite(value) or value<0:raise ValueError('Invalid metric result')
    return Decimal(str(round(value,8)))


def estimate(packet, request, frame_sizes):
    result=packet.model_copy(deep=True); result.room=Room()
    for b in result.books:b.spine_height_cm=None;b.spine_thickness_cm=None
    issues=[];proofs=[];diagnostics=[];targets={};book_ids={b.id for b in result.books}
    keys=[(t.kind,t.ref_id) for p in request.planes for t in p.targets]
    if len(keys)!=len(set(keys)) or len({p.id for p in request.planes})!=len(request.planes):
        raise ValueError('Each plane and physical target must have a unique ID; select one reviewed view')
    if any(kind=='book' and rid not in book_ids for kind,rid in keys):raise ValueError('Unknown physical book ID')
    rejected_kinds=set()
    def issue(ref,reason):issues.append(ReviewEntry(ref_id=ref,reason=reason))
    for plane in request.planes:
        try:
            size=frame_sizes[plane.anchor.frame_ref]
            diagnostics.append({'plane_id':plane.id,'frame_size_px':size,'edge_checks':edge_checks(plane.straight_lines,size),
                                'spine_failures':spine_checks(plane,size)})
            for failure in diagnostics[-1]['spine_failures']:issue(packet.sweep.id,failure)
            residual=straight_residual(plane.straight_lines,size)
            anchor_pixels=[(x*size[0],y*size[1]) for x,y in plane.anchor.corners]
            if len(anchor_pixels)!=4 or min(distance(a,b) for a,b in zip(anchor_pixels,anchor_pixels[1:]+anchor_pixels[:1]))<40:
                raise ValueError('Reference corners missing or reference edges under 40 pixels')
            w,h=float(plane.anchor.width_m),float(plane.anchor.height_m)
            transform=homography(plane.anchor.corners,w,h)
            mapped=[]
            for target in plane.targets:
                denominators=[transform[6]*x+transform[7]*y+transform[8] for x,y in plane.anchor.corners+target.points]
                if min(denominators)<=0<=max(denominators):raise ValueError('Reference and target cross a projective horizon')
                points=[project(transform,p) for p in target.points];polygon_area(points)
                # Bound extrapolation: no more than one reference width/height beyond it.
                if any(not(-w<=x<=2*w and -h<=y<=2*h) for x,y in points):
                    raise ValueError('Target too far outside reference; unsupported scale extrapolation')
                if min(distance((a[0]*size[0],a[1]*size[1]),(b[0]*size[0],b[1]*size[1])) for a,b in zip(target.points,target.points[1:]+target.points[:1]))<4:
                    raise ValueError('Target boundary under four pixels; insufficient resolution')
                mapped.append((target,points))
            proof={'plane':plane.model_dump(mode='json'),'homography':transform,'straight_edge_max_residual_px':residual,
                   'method':'planar_homography_pinhole_approximation','confidence':None,'mapped_targets':[]}
            for target,points in mapped:
                key=(target.kind,target.ref_id)
                if key in targets:raise ValueError('Duplicate target identity; choose one reviewed view per target')
            for target,points in mapped:
                targets[(target.kind,target.ref_id)]=(points,plane.id)
                proof['mapped_targets'].append({'kind':target.kind,'ref_id':target.ref_id,'points_m':points})
            proofs.append(proof)
        except (ValueError,KeyError) as error:
            rejected_kinds.update(t.kind for t in plane.targets)
            issue(packet.sweep.id,'Plane '+plane.id+' rejected: '+str(error))
    for book in result.books:
        target=targets.get(('book',book.id))
        if target and (sides:=rectangle_sides(target[0])):
            book.spine_thickness_cm=number(sides[0]*100);book.spine_height_cm=number(sides[1]*100)
        else:issue(book.id,'spine_height_cm/spine_thickness_cm null: missing accepted coplanar rectangular spine boundary.')
    floors=[v for (kind,rid),v in targets.items() if kind=='floor']
    floor=floors[0][0] if len(floors)==1 and request.complete_floor_boundary else None
    if floor:
        result.room.floor_area_m2=number(polygon_area(floor))
        sides=rectangle_sides(floor)
        if sides:result.room.length_m=number(max(sides));result.room.width_m=number(min(sides))
        else:issue(packet.sweep.id,'Non-rectangular floor: length_m/width_m null; floor_area_m2 uses the observed concave polygon, not a bounding box.')
    else:issue(packet.sweep.id,'length_m/width_m/floor_area_m2 null: no unique complete calibrated floor polygon.')
    walls=[targets.get(('wall',rid)) for rid in request.wall_order]
    valid_walls=bool(floor and len(walls)==len(floor) and len(set(request.wall_order))==len(walls) and all(walls))
    heights=[]
    if valid_walls:
        for index,wall in enumerate(walls):
            sides=rectangle_sides(wall[0]);edge=distance(floor[index],floor[(index+1)%len(floor)])
            if not sides or abs(sides[0]-edge)/edge>.05:valid_walls=False;break
            heights.append(sides[1])
    if valid_walls:
        result.room.wall_area_m2=number(sum(polygon_area(w[0]) for w in walls))
        if (max(heights)-min(heights))/max(heights)<=.05:result.room.height_m=number(sum(heights)/len(heights))
        else:issue(packet.sweep.id,'height_m null: wall heights inconsistent; no common flat-ceiling height.')
    else:issue(packet.sweep.id,'height_m/wall_area_m2 null: incomplete walls or wall widths inconsistent with floor-edge order; no hidden wall inferred.')
    if valid_walls and request.complete_shelving_coverage and 'shelving' not in rejected_kinds:
        try:
            area=0
            for rid,wall in zip(request.wall_order,walls):
                boundary,plane_id=wall;xs=[p[0] for p in boundary];ys=[p[1] for p in boundary]
                if any(min(abs(x-min(xs)),abs(x-max(xs)))>1e-6 or min(abs(y-min(ys)),abs(y-max(ys)))>1e-6 for x,y in boundary):raise ValueError('Wall is not axis aligned in calibration coordinates')
                rectangles=[]
                for (kind,key),(points,pid) in targets.items():
                    if kind!='shelving' or not key.startswith(rid+':'):continue
                    if pid!=plane_id:raise ValueError('Shelving must use its associated wall calibration plane')
                    xx=[p[0] for p in points];yy=[p[1] for p in points]
                    if not rectangle_sides(points) or any(min(abs(x-min(xx)),abs(x-max(xx)))>1e-6 or min(abs(y-min(yy)),abs(y-max(yy)))>1e-6 for x,y in points):raise ValueError('Only wall-aligned rectangular shelving silhouettes supported')
                    a,b,c,d=max(min(xx),min(xs)),max(min(yy),min(ys)),min(max(xx),max(xs)),min(max(yy),max(ys))
                    if c>a and d>b:rectangles.append((a,b,c,d))
                area+=union_rectangles(rectangles)
            unknown=[key for kind,key in targets if kind=='shelving' and not any(key.startswith(rid+':') for rid in request.wall_order)]
            if unknown:raise ValueError('Shelving has no associated wall')
            result.room.shelved_wall_area_m2=number(area)
        except ValueError as error:issue(packet.sweep.id,'shelved_wall_area_m2 null: '+str(error))
    else:issue(packet.sweep.id,'shelved_wall_area_m2 null: complete supported walls and shelving coverage required.')
    if any(getattr(result.room,f) is not None for f in ['length_m','width_m','height_m','floor_area_m2','wall_area_m2','shelved_wall_area_m2']):
        result.room.scale_method='single-frame planar homographies; declared reference object/known shelf dimensions; checked pinhole approximation'
    issue(packet.sweep.id,'Conditional planar estimates: human coplanarity/coverage annotations; confidence null, no validated real-world accuracy. Nonplanar, hidden, curved and multi-view geometry remains unsupported.')
    result.measurement_assessment=None
    result.measurement_estimate={'method':'planar_v1','request':request.model_dump(mode='json'),'planes':proofs,'diagnostics':diagnostics,'issues':[i.model_dump() for i in issues]}
    return finalize_packet(result)
