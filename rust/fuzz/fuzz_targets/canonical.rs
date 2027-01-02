//! Fuzz target of the canonical form.
#![no_main]
use forms_mini::*;
use libfuzzer_sys::fuzz_target;

// The canonical bytes of a string are valid JSON that reads back as the string.
fuzz_target!(|s: String| {
    let b = canonical_bytes(&Node::new(Value::Str(s.clone()))).unwrap();
    assert_eq!(serde_json::from_slice::<String>(&b).unwrap(), s);
});
