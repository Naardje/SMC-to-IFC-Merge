package com.solibri.sae.redox;
public class PropertySet implements java.io.Serializable {
    public String name; public java.util.ArrayList<Object> propertyList = new java.util.ArrayList<>();
    public PropertySet(String n) { name = n; }
}
