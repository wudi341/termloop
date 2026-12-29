//! Binary command bytes from ttyd 1.7.7 src/server.h.
use serde::Deserialize;

// Opt-in number of output frames between browser render acknowledgements.
pub const OUTPUT_WINDOW: u8 = 32;

#[derive(Deserialize, Debug, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Size {
    pub columns: u16,
    pub rows: u16,
}

impl Size {
    fn checked(self) -> Option<Self> {
        ((1..=512).contains(&self.columns) && (1..=256).contains(&self.rows)).then_some(self)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Init {
    #[serde(rename = "AuthToken", default)]
    token: String,
    #[serde(rename = "outputWindow", default)]
    output_window: u8,
    columns: u16,
    rows: u16,
}

pub fn initial(data: &[u8]) -> Option<(Size, bool)> {
    if !data.starts_with(b"{") {
        return None;
    }
    let Init {
        token,
        output_window,
        columns,
        rows,
    } = serde_json::from_slice(data).ok()?;
    if !token.is_empty() || !matches!(output_window, 0 | OUTPUT_WINDOW) {
        return None;
    }
    Some((Size { columns, rows }.checked()?, output_window != 0))
}

#[derive(Debug, PartialEq)]
pub enum Control<'a> {
    Input(&'a [u8]),
    Resize(Size),
    Pause,
    Resume,
}

pub fn control(data: &[u8]) -> Option<Control<'_>> {
    match data {
        [b'0', payload @ ..] => Some(Control::Input(payload)),
        [b'1', json @ ..] if json.starts_with(b"{") => Some(Control::Resize(
            serde_json::from_slice::<Size>(json).ok()?.checked()?,
        )),
        b"2" => Some(Control::Pause),
        b"3" => Some(Control::Resume),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn init_requires_size_and_never_accepts_arguments() {
        let minimal = Size {
            columns: 1,
            rows: 1,
        };
        assert_eq!(
            initial(br#"{"rows":1,"columns":1}"#),
            Some((minimal, false))
        );
        assert_eq!(
            initial(br#"{"AuthToken":"","columns":512,"rows":256,"outputWindow":32}"#),
            Some((
                Size {
                    columns: 512,
                    rows: 256
                },
                true
            ))
        );
        for data in [
            &b"{}"[..],
            b"[]",
            br#"{"rows":1,"columns":2,"command":"test"}"#,
            br#"{"rows":1,"columns":2,"outputWindow":33}"#,
            br#"{"rows":1,"columns":2,"AuthToken":"dummy"}"#,
            br#"{"rows":1,"columns":2,"rows":3}"#,
            br#"{"rows":1,"columns":65536}"#,
            br#"{"rows":0,"columns":1}"#,
            br#"{"rows":1,"columns":1.5}"#,
            br#"{"rows":2,"columns":2}tail"#,
        ] {
            assert!(initial(data).is_none());
        }
    }

    #[test]
    fn control_frame_shapes_are_disjoint() {
        assert_eq!(control(b"0\x00\xff"), Some(Control::Input(&[0, 255])));
        assert_eq!(control(b"2"), Some(Control::Pause));
        assert_eq!(control(b"3"), Some(Control::Resume));
        assert_eq!(
            control(br#"1{"columns":80,"rows":24}"#),
            Some(Control::Resize(Size {
                columns: 80,
                rows: 24
            }))
        );
        for data in [
            &b""[..],
            b"1[80,24]",
            b"3x",
            b"2 ",
            b"\x01",
            b"{}",
            br#"1{"columns":80,"rows":24,"AuthToken":""}"#,
        ] {
            assert!(control(data).is_none());
        }
    }
}
