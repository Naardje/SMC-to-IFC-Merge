package com.solibri.sae.geometry;
public class TransformationMatrix implements java.io.Serializable {
    public int versionOnStream = 1; transient double[] m;
    public TransformationMatrix(double[] m) { this.m = m; }
    private void writeObject(java.io.ObjectOutputStream out) throws java.io.IOException { out.defaultWriteObject(); out.writeObject(m); }
}
