//! Fuzz target of the numeric profile.
#![no_main]
use forms_mini::*;
use libfuzzer_sys::fuzz_target;

// An accepted token is the one spelling of an integer within the limit.
fuzz_target!(|s: &str| {
    if numeric_profile_token(s) {
        let i: i64 = s.parse().unwrap();
        assert_eq!(i.to_string(), s);
        assert!(i.unsigned_abs() <= NUMERIC_PROFILE_LIMIT.unsigned_abs());
    }
});
