// Builds tests/fixture.smc: a tiny SMC mirroring the structure of a real
// Solibri Office SMC (same class and field names, made-up data).
// Run from this folder:
//   javac -d build MakeFixture.java $(find com -name '*.java') && java -cp build MakeFixture ../fixture.smc
import com.solibri.sae.solibri.construction.*;
import com.solibri.sae.solibri.construction.structure.SReinforcingBar;
import com.solibri.sae.solibri.*;
import com.solibri.sae.geometry.*;
import com.solibri.sae.geometry.profile.*;
import com.solibri.sae.redox.*;
import java.io.*;
import java.util.*;
import java.util.zip.*;

public class MakeFixture {
    static final double[] ID = {1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1};

    static SModel model(String code, String ifc, String category, double[] matrix) {
        SModel m = new SModel();
        m.shortName = code;
        ExternalFile ef = new ExternalFile();
        ef.file = new File(ifc);
        m.externalFiles.put("IFC", ef);
        m.coordinateSystem = new CoordinateSystem(matrix, null);
        PropertySet root = new PropertySet(null);
        PropertySet add = new PropertySet("Additional Data");
        add.propertyList.add(new ObjectProperty("Categories", new String[]{category}));
        PropertySet schema = new PropertySet("IFC_FILE_SCHEMA");
        schema.propertyList.add(new ObjectProperty("SCHEMA_NAME", "IFC4"));
        root.propertyList.add(add);
        root.propertyList.add(schema);
        m.extensionPropertySupport = root;
        return m;
    }

    static <T extends SElement> T el(T e, String guid, String ifcType, String label, CoordinateSystem cs) {
        e.uniqueId = (guid + "0000000000000000000000").substring(0, 22); e.ifcType = ifcType; e.label = new StringProperty(null, label); e.coordinateSystem = cs;
        return e;
    }

    static ParametricProfile profile(int type, double[] tm, Double... params) {
        ParametricProfile p = new ParametricProfile();
        p.type = new ParametricProfileTypes(type);
        p.transform = new TransformationMatrix(tm);
        p.parameters = params;
        return p;
    }

    static Extrusion extrusion(Object profile, Point... route) {
        Extrusion e = new Extrusion();
        e.profile = new ProfileProperty(profile);
        e.route = new PointListProperty(Arrays.asList((Object[]) route));
        return e;
    }

    /** project -> site -> building -> storey -> [plate with a chamfer, rebar] */
    static List<Object> content(SModel m, String prefix) {
        List<Object> rels = new ArrayList<>();
        SProject project = el(new SProject(), prefix + "PROJECT0000000000", "IfcProject", "P", null);
        SSite site = el(new SSite(), prefix + "SITE0000000000000", "IfcSite", "Site",
            new CoordinateSystem(null, m.coordinateSystem));
        SBuilding building = el(new SBuilding(), prefix + "BUILDING000000000", "IfcBuilding", "Building",
            new CoordinateSystem(null, site.coordinateSystem));
        SBuildingStorey storey = el(new SBuildingStorey(), prefix + "STOREY00000000000", "IfcBuildingStorey", "Storey",
            new CoordinateSystem(null, building.coordinateSystem));
        // 2000 x 1000 x 60 plate at x=3000 in the storey, with a 10 mm chamfer along y=1000
        SBuildingElementPart plate = el(new SBuildingElementPart(), prefix + "PLATE000000000000",
            "IfcBuildingElementPart", "Plate",
            new CoordinateSystem(new double[]{1,0,0,3000, 0,1,0,0, 0,0,1,0, 0,0,0,1}, storey.coordinateSystem));
        plate.bimToolId = "N1";
        Halfspace hs = new Halfspace();
        hs.pt = new Point(0, 990, 0);
        hs.normal = new Point(0, Math.sqrt(0.5), -Math.sqrt(0.5));
        CSGSolid csg = new CSGSolid();
        csg.origin = new ObjectProperty(null, plate.coordinateSystem);
        csg.child1 = extrusion(profile(7, new double[]{1,0,0,1000, 0,1,0,500, 0,0,1,0, 0,0,0,1}, 2000.0, 1000.0),
            new Point(0, 0, 0), new Point(0, 0, 60));
        csg.child2 = hs;
        csg.child2Transformation = new TransformationMatrix(ID);
        plate.children.add(csg);
        PropertySet ps = new PropertySet(null);
        PropertySet q = new PropertySet("BaseQuantities");
        q.propertyList.add(new DoubleProperty("NetArea", 2.0, "IFCAREAMEASURE"));
        ps.propertyList.add(q);
        plate.extensionPropertySupport = ps;
        // straight bar of radius 5 along x from (100,100,30) to (1900,100,30) in plate coordinates
        SReinforcingBar bar = el(new SReinforcingBar(), prefix + "BAR00000000000000", "IfcReinforcingBar", "Bar",
            new CoordinateSystem(null, plate.coordinateSystem));
        Extrusion be = extrusion(profile(10, ID, 5.0), new Point(100, 100, 30), new Point(1900, 100, 30));
        be.origin = new ObjectProperty(null, bar.coordinateSystem);
        bar.children.add(be);
        rels.add(new SContains(project, site));
        rels.add(new SContains(site, building));
        rels.add(new SContains(building, storey));
        rels.add(new SContains(storey, plate));
        rels.add(new SDecomposes(plate, bar));
        return rels;
    }

    public static void main(String[] a) throws Exception {
        SModel project = new SModel();
        SModel A = model("A", "C:\\Projects\\demo\\Arch.ifc", "Cat2",
            new double[]{1,0,0,500000, 0,1,0,400000, 0,0,1,0, 0,0,0,1});
        SModel B = model("B", "C:\\Projects\\demo\\Constr.ifc", "Cat1",
            new double[]{0,-1,0,100, 1,0,0,0, 0,0,1,-200, 0,0,0,1});
        SModel C = model("C", "C:\\Projects\\demo\\Mep.ifc", "Cat2", null);
        project.children.add(A);
        project.children.add(B);
        project.children.add(C);
        project.children.addAll(content(A, "AA"));
        project.children.addAll(content(B, "BB"));
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        try (ObjectOutputStream out = new ObjectOutputStream(bytes)) { out.writeObject(project); }
        try (ZipOutputStream zip = new ZipOutputStream(new FileOutputStream(a[0]))) {
            zip.putNextEntry(new ZipEntry("fixture.smc"));
            zip.write(bytes.toByteArray());
            zip.closeEntry();
        }
    }
}
