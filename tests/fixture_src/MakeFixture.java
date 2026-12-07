// Builds tests/fixture.smc: a tiny SMC mirroring the structure of a real
// Solibri Office SMC (same class and field names, fake data).
// Run from this folder:  javac MakeFixture.java && java MakeFixture ../fixture.smc
import com.solibri.sae.solibri.construction.SModel;
import com.solibri.sae.geometry.CoordinateSystem;
import com.solibri.sae.redox.*;
import java.io.*;
import java.util.zip.*;

public class MakeFixture {
    static SModel model(String code, String ifc, String category, double[] matrix) {
        SModel m = new SModel();
        m.shortName = code;
        ExternalFile ef = new ExternalFile();
        ef.file = new File(ifc);
        m.externalFiles.put("IFC", ef);
        m.coordinateSystem = new CoordinateSystem();
        m.coordinateSystem.matrix = matrix;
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

    public static void main(String[] a) throws Exception {
        SModel project = new SModel();
        project.children.add(model("A", "C:\\Projects\\demo\\Arch.ifc", "Cat2",
            new double[]{1,0,0,500000, 0,1,0,400000, 0,0,1,0, 0,0,0,1}));
        project.children.add(model("B", "C:\\Projects\\demo\\Constr.ifc", "Cat1",
            new double[]{0,-1,0,100, 1,0,0,0, 0,0,1,-200, 0,0,0,1}));
        project.children.add(model("C", "C:\\Projects\\demo\\Mep.ifc", "Cat2", null));
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        try (ObjectOutputStream out = new ObjectOutputStream(bytes)) { out.writeObject(project); }
        try (ZipOutputStream zip = new ZipOutputStream(new FileOutputStream(a[0]))) {
            zip.putNextEntry(new ZipEntry("fixture.smc"));
            zip.write(bytes.toByteArray());
            zip.closeEntry();
        }
    }
}
