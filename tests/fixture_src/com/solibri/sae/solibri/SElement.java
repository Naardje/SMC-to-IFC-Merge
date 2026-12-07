package com.solibri.sae.solibri;
public class SElement implements java.io.Serializable {
    public String uniqueId, ifcType, bimToolId;
    public com.solibri.sae.redox.StringProperty label, objectType, predefinedType;
    public com.solibri.sae.geometry.CoordinateSystem coordinateSystem;
    public java.util.Vector<Object> children = new java.util.Vector<>();
    public com.solibri.sae.redox.PropertySet extensionPropertySupport;
    public Object type;
}
