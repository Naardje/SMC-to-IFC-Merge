package com.solibri.sae.solibri.construction;
public class SModel implements java.io.Serializable {
    public String shortName;
    public java.util.HashMap<String, Object> externalFiles = new java.util.HashMap<>();
    public com.solibri.sae.geometry.CoordinateSystem coordinateSystem;
    public com.solibri.sae.redox.PropertySet extensionPropertySupport;
    public java.util.Vector<Object> children = new java.util.Vector<>();
    public java.io.File file;
}
