package com.solibri.sae.redox;
public class ObjectProperty implements java.io.Serializable {
    public String name; public Object value;
    public ObjectProperty(String n, Object v) { name = n; value = v; }
}
