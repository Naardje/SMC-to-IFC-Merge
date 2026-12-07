package com.solibri.sae.redox;
public class StringProperty implements java.io.Serializable {
    public String name; public Object value; public String importedValueType; public Object parent;
    public StringProperty(String n, Object v) { name = n; value = v; }
}
