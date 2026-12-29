// SPDX-License-Identifier: MIT
//! Offline query interface over the NVIDIA 340.108 RM-control catalogue.
//!
//! This module is deliberately not wired into [`crate::rmapi::abi`] yet:
//! GT216's runtime R340 ABI and handler bodies are still being ported, so the
//! active RM interface keeps its existing selection behavior.  It provides the
//! recovered metadata for the next slice:
//!
//! * 340 exported method records are 16 bytes: `{id u32, flags_size u32,
//!   handler u64}`.  The low 16 bits of `flags_size` are the parameter size and
//!   the high 16 bits are method flags (`0x0000ffff` with a zero handler marks
//!   the end of a table).
//! * The upper 16 bits of a nonzero method ID name its external class ID.  The
//!   catalogue keeps 47 classes, 49 tables (two classes have two tables) and
//!   997 exported methods with 992 distinct IDs.
//! * `_nv015092rm` / the lookup at 0x519d60 searches a class table by full
//!   method ID and checks a non-zero parameter-size word against the request
//!   size (`0x25` on mismatch).
//!
//! All handlers are still unported: [`Tesla340RmApi::dispatch_offline`] refuses
//! every command with `NOT_SUPPORTED` and leaves the parameter block untouched.

use crate::rmapi::status;
use nv_rs_abi::NvStatus;

pub use super::tesla340_resources::{
    Tesla340ResourceParameter, RESOURCE_JSON_SHA256, RESOURCE_PARAMETERS,
};
pub use super::tesla340_tables::{
    Tesla340Class, Tesla340ControlMethod, Tesla340MethodTable, CLASSES, INPUT_JSON_SHA256, METHODS,
    SOURCE_KO_SHA256, SOURCE_KO_SIZE, TABLES,
};

/// Find an external class's table range by its class ID.
pub fn find_class(class_id: u16) -> Option<&'static Tesla340Class> {
    let index = CLASSES
        .binary_search_by(|class| class.class_id.cmp(&class_id))
        .ok()?;
    CLASSES.get(index)
}

/// The 16-byte method tables owned by `class`.
pub fn tables_of(class: &Tesla340Class) -> &'static [Tesla340MethodTable] {
    let first = class.first_table as usize;
    let end = first + class.table_count as usize;
    TABLES.get(first..end).unwrap_or(&[])
}

/// The methods exported by one 16-byte method table.
pub fn methods_of(table: &Tesla340MethodTable) -> &'static [Tesla340ControlMethod] {
    let first = table.first_method as usize;
    let end = first + table.method_count as usize;
    METHODS.get(first..end).unwrap_or(&[])
}

/// Find an exported method by its class ID and full 32-bit command word.
///
/// Class `0x307c` has two one-method tables with the same ID and different
/// handler addresses (per-chip variants); the lower-offset table wins here.
/// Callers that need the exact per-chip variant should inspect [`tables_of`].
pub fn find_method_for_class(class_id: u16, cmd: u32) -> Option<&'static Tesla340ControlMethod> {
    let class = find_class(class_id)?;
    for table in tables_of(class) {
        if let Some(method) = methods_of(table).iter().find(|method| method.id == cmd) {
            return Some(method);
        }
    }
    None
}

/// Find any exported method by its full 32-bit command word.
///
/// Returns the first table-order match; use [`find_method_for_class`] when
/// class ownership matters.
pub fn find_method(cmd: u32) -> Option<&'static Tesla340ControlMethod> {
    METHODS.iter().find(|method| method.id == cmd)
}

/// Find an allocatable 340 class's allocation-parameter metadata.
pub fn find_resource_parameter(class_id: u16) -> Option<&'static Tesla340ResourceParameter> {
    let index = RESOURCE_PARAMETERS
        .binary_search_by(|row| row.class_id.cmp(&class_id))
        .ok()?;
    RESOURCE_PARAMETERS.get(index)
}

/// Resolve the 340 allocation parameter-size gate for `class_id`.
///
/// A null `pAllocParms` is refused with `INVALID_ARGUMENT` when the class
/// requires it; otherwise null maps to size 0 and a non-null pointer maps to
/// the class's fixed allocation parameter size.
pub const fn allocation_parameter_size(
    parameter: &Tesla340ResourceParameter,
    pointer_nonnull: bool,
) -> Option<u32> {
    if parameter.required && !pointer_nonnull {
        None
    } else if pointer_nonnull {
        Some(parameter.allocation_parameter_size as u32)
    } else {
        Some(0)
    }
}

/// Whether a request length satisfies a method's parameter-size gate.
///
/// 340 stores zero for methods without a fixed size (the lookup skips its size
/// check in that case); otherwise the request size must match exactly.
pub const fn parameter_size_matches(method: &Tesla340ControlMethod, params_len: usize) -> bool {
    method.parameter_size == 0 || method.parameter_size as usize == params_len
}

/// Offline metadata entry point for the unported 340.108 RM API.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Tesla340RmApi;

impl Tesla340RmApi {
    pub const fn new() -> Self {
        Self
    }

    /// Refuse a command without touching its parameter block.
    ///
    /// No 340 handler body has been ported yet, so known and unknown commands
    /// both answer `NOT_SUPPORTED` rather than fabricating a reply.
    pub fn dispatch_offline(&self, _cmd: u32, _params: &mut [u8]) -> Result<(), NvStatus> {
        Err(status::NOT_SUPPORTED)
    }
}

impl Default for Tesla340RmApi {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn catalogue_counts_and_source_identity_match_340_oracle() {
        assert_eq!(SOURCE_KO_SIZE, 14_248_040);
        assert_eq!(
            SOURCE_KO_SHA256,
            "3f96873b00a2252fbb6610eb3ecc315ccc5b685a2fc7dd61a24a43ccac34b12e"
        );
        assert_eq!(
            INPUT_JSON_SHA256,
            "6166028ba098af6efb341af1ea8375584bc2a165f31ba68c4306db7b79e7808c"
        );
        assert_eq!(CLASSES.len(), 47);
        assert_eq!(TABLES.len(), 49);
        assert_eq!(METHODS.len(), 997);
        let mut ids = [0u32; METHODS.len()];
        for (slot, method) in ids.iter_mut().zip(METHODS.iter()) {
            *slot = method.id;
        }
        ids.sort_unstable();
        let mut distinct = 0usize;
        for (index, id) in ids.iter().enumerate() {
            if index == 0 || ids[index - 1] != *id {
                distinct += 1;
            }
        }
        assert_eq!(distinct, 992);
    }

    #[test]
    fn class_table_ranges_are_sorted_and_cover_every_record() {
        for pair in CLASSES.windows(2) {
            assert!(pair[0].class_id < pair[1].class_id);
        }
        let mut next_table = 0usize;
        let mut next_method = 0usize;
        for class in &CLASSES {
            let tables = tables_of(class);
            assert_eq!(tables.len(), class.table_count as usize);
            assert_eq!(class.first_table as usize, next_table);
            for table in tables {
                assert_eq!(table.class_id, class.class_id);
                let methods = methods_of(table);
                assert_eq!(methods.len(), table.method_count as usize);
                assert_eq!(table.first_method as usize, next_method);
                for method in methods {
                    assert_eq!(method.class_id, class.class_id);
                    assert_eq!(method.id >> 16, u32::from(class.class_id));
                    assert_eq!(
                        method.flags_size,
                        (u32::from(method.flags) << 16) | u32::from(method.parameter_size)
                    );
                }
                next_method += methods.len();
                next_table += 1;
            }
        }
        assert_eq!(next_table, TABLES.len());
        assert_eq!(next_method, METHODS.len());
    }

    #[test]
    fn representative_340_methods_match_the_oracle_tables() {
        let controls = find_method_for_class(0x41, 0x0041_0112).expect("root 0x112");
        assert_eq!(controls.parameter_size, 12);
        assert_eq!(controls.flags, 0);
        let device = find_method_for_class(0x80, 0x0080_1806).expect("device 0x1806");
        assert_eq!(device.parameter_size, 0xb0);
        assert_eq!(device.flags, 1);
        let subdevice = find_method_for_class(0x2080, 0x2080_0801).expect("subdevice 0x801");
        assert_eq!(subdevice.parameter_size, 16);
        assert_eq!(subdevice.flags, 0);
        let large = find_method_for_class(0x2080, 0x2080_1004).expect("subdevice 0x1004");
        assert_eq!(large.parameter_size, 0x608);
        let display = find_method_for_class(0x73, 0x0073_0101).expect("display 0x101");
        assert_eq!(display.parameter_size, 16);

        // Two classes have two tables; 0x307c's tables are per-chip variants.
        let gt_variants = tables_of(find_class(0x307c).unwrap());
        assert_eq!(gt_variants.len(), 2);
        assert_ne!(gt_variants[0].table_offset, gt_variants[1].table_offset);
        assert_ne!(
            methods_of(&gt_variants[0])[0].handler_address,
            methods_of(&gt_variants[1])[0].handler_address
        );
        assert_eq!(find_method(0x307c_0101).unwrap().id, 0x307c_0101);
        assert!(find_method(0x1234_5678).is_none());
    }

    #[test]
    fn parameter_gate_skips_zero_and_checks_exact_other_sizes() {
        let zero = find_method_for_class(0x2080, 0x2080_0801).unwrap();
        assert_eq!(zero.parameter_size, 16);
        assert!(parameter_size_matches(zero, 16));
        assert!(!parameter_size_matches(zero, 15));
        let no_size = find_method_for_class(0x41, 0x0041_0113).unwrap();
        assert_eq!(no_size.parameter_size, 0);
        assert!(parameter_size_matches(no_size, 0));
        assert!(parameter_size_matches(no_size, 123));
        let fixed = find_method_for_class(0x80, 0x0080_1806).unwrap();
        assert!(!parameter_size_matches(fixed, 0));
        assert!(parameter_size_matches(fixed, 0xb0));
    }

    #[test]
    fn resource_parameter_gates_match_the_emulated_340_switches() {
        assert_eq!(
            RESOURCE_JSON_SHA256,
            "e765dab3e5afbcfc50c8ff51aedfb894e7474cb6f28fe67a11c69b9e0e110c9d"
        );
        assert_eq!(RESOURCE_PARAMETERS.len(), 252);
        for pair in RESOURCE_PARAMETERS.windows(2) {
            assert!(pair[0].class_id < pair[1].class_id);
        }
        let root = find_resource_parameter(0x41).expect("root class");
        assert_eq!(
            (
                root.allocation_parameter_size,
                root.required,
                root.alloc_flags
            ),
            (4, true, 0x20)
        );
        assert_eq!(allocation_parameter_size(root, true), Some(4));
        assert_eq!(allocation_parameter_size(root, false), None);
        let device = find_resource_parameter(0x80).expect("device class");
        assert_eq!(
            (
                device.allocation_parameter_size,
                device.required,
                device.alloc_flags
            ),
            (40, false, 4)
        );
        assert_eq!(allocation_parameter_size(device, true), Some(40));
        assert_eq!(allocation_parameter_size(device, false), Some(0));
        let subdevice = find_resource_parameter(0x2080).expect("subdevice class");
        assert_eq!(
            (subdevice.allocation_parameter_size, subdevice.required),
            (4, false)
        );
        let display = find_resource_parameter(0x73).expect("display class");
        assert_eq!(
            (display.allocation_parameter_size, display.alloc_flags),
            (0, 0)
        );
        let cumem = find_resource_parameter(0x90c0).expect("Kepler compute class");
        assert_eq!(
            (cumem.allocation_parameter_size, cumem.required),
            (16, false)
        );
        assert!(find_resource_parameter(0xffff).is_none());
    }

    #[test]
    fn offline_dispatch_refuses_known_and_unknown_without_touching_params() {
        let api = Tesla340RmApi::new();
        let mut params = [0x5au8; 16];
        let method = find_method(0x2080_0801).unwrap();
        assert_eq!(
            api.dispatch_offline(method.id, &mut params),
            Err(status::NOT_SUPPORTED)
        );
        assert_eq!(params, [0x5au8; 16]);
        assert_eq!(
            api.dispatch_offline(0xdead_beef, &mut params),
            Err(status::NOT_SUPPORTED)
        );
        assert_eq!(params, [0x5au8; 16]);
    }
}
