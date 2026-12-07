package com.solibri.sae.geometry;
public class CoordinateSystem implements java.io.Serializable {
    public double[] matrix; public com.solibri.sae.redox.ObjectProperty origin;
    public CoordinateSystem() {}
    public CoordinateSystem(double[] m, CoordinateSystem parent) {
        matrix = m; origin = new com.solibri.sae.redox.ObjectProperty(null, parent);
    }
}
