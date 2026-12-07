package com.solibri.sae.geometry;
public class CSGSolid implements java.io.Serializable {
    public com.solibri.sae.redox.ObjectProperty origin; public Object child1, child2;
    public TransformationMatrix child2Transformation; public Object operation = new Difference();
}
