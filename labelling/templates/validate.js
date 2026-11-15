"use strict";
// Interpret the exact six provider schemas embedded by the compiler. No URL is fetched.
function validateContract(name, value, schemas) {
  const uri = `https://railway.invalid/contracts/schema/${name}.schema.json`;
  function check(schema, value, path) {
    const fail = text => { throw new Error(`Schema ${path}: ${text}`); };
    if (schema.$ref) {
      const [base, fragment] = schema.$ref.split("#");
      let referenced = schemas[base];
      if (!referenced) fail("unresolved local reference");
      for (const part of (fragment || "").split("/").filter(Boolean)) referenced = referenced[part.replaceAll("~1", "/").replaceAll("~0", "~")];
      check(referenced, value, path);
    }
    function matches(branch) { try { check(branch, value, path); return true; } catch (_) { return false; } }
    if (schema.anyOf && !schema.anyOf.some(matches)) fail("does not match an allowed shape");
    if (schema.oneOf && schema.oneOf.filter(matches).length !== 1) fail("does not match exactly one allowed shape");
    for (const branch of schema.allOf || []) check(branch, value, path);
    if (schema.if && matches(schema.if) && schema.then) check(schema.then, value, path);
    if (Object.hasOwn(schema, "const") && JSON.stringify(value) !== JSON.stringify(schema.const)) fail("unexpected constant");
    if (schema.enum && !schema.enum.includes(value)) fail("outside allowed labels");
    if (schema.type) {
      const correct = schema.type === "null" ? value === null : schema.type === "array" ? Array.isArray(value) : schema.type === "object" ? value !== null && typeof value === "object" && !Array.isArray(value) : schema.type === "integer" ? Number.isInteger(value) : schema.type === "number" ? typeof value === "number" && Number.isFinite(value) : typeof value === schema.type;
      if (!correct) fail(`expected ${schema.type}`);
    }
    if (typeof value === "string") {
      if (schema.minLength !== undefined && [...value].length < schema.minLength || schema.maxLength !== undefined && [...value].length > schema.maxLength) fail("invalid text length");
      if (schema.pattern && !new RegExp(schema.pattern).test(value)) fail("invalid text format");
      if (schema.format === "uuid" && !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)) fail("invalid UUID");
      if (schema.format === "date-time" && (!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z$/.test(value) || Number.isNaN(Date.parse(value)))) fail("invalid UTC timestamp");
      if (schema.format === "date" && (!/^\d{4}-\d\d-\d\d$/.test(value) || Number.isNaN(Date.parse(value)) || new Date(value).toISOString().slice(0,10) !== value)) fail("invalid calendar date");
    }
    if (typeof value === "number" && (schema.minimum !== undefined && value < schema.minimum || schema.maximum !== undefined && value > schema.maximum)) fail("outside numeric bounds");
    if (Array.isArray(value)) {
      if (schema.minItems !== undefined && value.length < schema.minItems || schema.maxItems !== undefined && value.length > schema.maxItems) fail("invalid item count");
      if (schema.uniqueItems && new Set(value.map(entry => JSON.stringify(entry))).size !== value.length) fail("repeated items");
      if (schema.items) value.forEach((entry, index) => check(schema.items, entry, `${path}/${index}`));
    } else if (value !== null && typeof value === "object") {
      for (const field of schema.required || []) if (!Object.hasOwn(value, field)) fail(`missing ${field}`);
      for (const [field, entry] of Object.entries(value)) {
        if (schema.properties && Object.hasOwn(schema.properties, field)) check(schema.properties[field], entry, `${path}/${field}`);
        else if (schema.additionalProperties === false) fail(`unknown ${field}`);
      }
    }
  }
  if (!schemas[uri]) throw new Error(`Missing provider schema ${name}`);
  check(schemas[uri], value, name);
}
