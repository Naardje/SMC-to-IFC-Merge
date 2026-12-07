package com.solibri.sae.redox;
public class DoubleProperty implements java.io.Serializable {
    public String name; public Double value; public String importedValueType; public int quantityType;
    public DoubleProperty(String n, double v, String t) { name = n; value = v; importedValueType = t; }
}
