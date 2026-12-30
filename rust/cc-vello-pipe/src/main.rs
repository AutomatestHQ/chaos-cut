// SPDX-License-Identifier: Apache-2.0
//! CLI entrypoint for `cc-vello-pipe`: deterministic bounded CPU RGBA frame pipe.

use std::env;
use std::io::{self, Read, Write};
use std::process::ExitCode;

use cc_vello_pipe::{
    compose_frame, default_night_navy_scene, encode_png_rgba, parse_scene_json, sha256_hex,
    PipeError, Sha256Hasher, MAX_SCENE_JSON_BYTES,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum OutputFormat {
    Raw,
    Png,
}

struct CliConfig {
    scene_stdin: bool,
    format: OutputFormat,
    emit_checksum: bool,
    positional: Vec<String>,
}

fn parse_cli(args: &[String]) -> Result<CliConfig, PipeError> {
    let mut cfg = CliConfig {
        scene_stdin: false,
        format: OutputFormat::Raw,
        emit_checksum: false,
        positional: Vec::new(),
    };
    let mut i = 1usize;
    while i < args.len() {
        match args[i].as_str() {
            "--scene-stdin" | "--stdin" => {
                cfg.scene_stdin = true;
            }
            "--checksum" => {
                cfg.emit_checksum = true;
            }
            "--format" => {
                i += 1;
                let val = args
                    .get(i)
                    .ok_or_else(|| PipeError::InvalidInput("--format requires raw|png".into()))?;
                cfg.format = match val.as_str() {
                    "raw" => OutputFormat::Raw,
                    "png" => OutputFormat::Png,
                    other => {
                        return Err(PipeError::InvalidInput(format!(
                            "unsupported --format '{other}' (expected raw or png)"
                        )))
                    }
                };
            }
            flag if flag.starts_with("--format=") => {
                let val = &flag["--format=".len()..];
                cfg.format = match val {
                    "raw" => OutputFormat::Raw,
                    "png" => OutputFormat::Png,
                    other => {
                        return Err(PipeError::InvalidInput(format!(
                            "unsupported --format '{other}' (expected raw or png)"
                        )))
                    }
                };
            }
            flag if flag.starts_with('-') => {
                return Err(PipeError::InvalidInput(format!("unknown flag '{flag}'")));
            }
            pos => cfg.positional.push(pos.to_string()),
        }
        i += 1;
    }
    if cfg.scene_stdin && !cfg.positional.is_empty() {
        return Err(PipeError::InvalidInput(
            "positional arguments cannot be combined with --scene-stdin".into(),
        ));
    }
    if cfg.positional.len() > 3 {
        return Err(PipeError::InvalidInput(
            "expected at most 3 positional arguments: <width> <height> <frames>".into(),
        ));
    }
    Ok(cfg)
}

fn read_bounded_stdin() -> Result<Vec<u8>, PipeError> {
    let limit = (MAX_SCENE_JSON_BYTES as u64) + 1;
    let mut buf = Vec::new();
    io::stdin().lock().take(limit).read_to_end(&mut buf)?;
    if buf.len() > MAX_SCENE_JSON_BYTES {
        return Err(PipeError::InvalidInput(format!(
            "stdin payload exceeds anti-DoS cap of {MAX_SCENE_JSON_BYTES} bytes"
        )));
    }
    Ok(buf)
}

fn run(args: &[String]) -> Result<(), PipeError> {
    let cfg = parse_cli(args)?;
    let scene = if cfg.scene_stdin {
        let payload = read_bounded_stdin()?;
        parse_scene_json(&payload)?
    } else {
        let width = match cfg.positional.first() {
            Some(s) => s
                .parse::<u32>()
                .map_err(|_| PipeError::InvalidInput(format!("invalid width '{s}'")))?,
            None => 1080,
        };
        let height = match cfg.positional.get(1) {
            Some(s) => s
                .parse::<u32>()
                .map_err(|_| PipeError::InvalidInput(format!("invalid height '{s}'")))?,
            None => 1920,
        };
        let frames = match cfg.positional.get(2) {
            Some(s) => s
                .parse::<u32>()
                .map_err(|_| PipeError::InvalidInput(format!("invalid frames '{s}'")))?,
            None => 1,
        };
        default_night_navy_scene(width, height, frames)?
    };

    if cfg.format == OutputFormat::Png && scene.frames != 1 {
        return Err(PipeError::InvalidInput(format!(
            "--format png requires frames == 1, got {}",
            scene.frames
        )));
    }

    let frame = compose_frame(&scene)?;
    let mut out = io::stdout().lock();
    match cfg.format {
        OutputFormat::Raw => {
            if cfg.emit_checksum {
                let mut hasher = Sha256Hasher::new();
                for _ in 0..scene.frames {
                    hasher.update(&frame);
                }
                let digest = hasher.finalize_hex();
                writeln!(io::stderr(), "sha256:{digest}")?;
            }
            for _ in 0..scene.frames {
                out.write_all(&frame)?;
            }
        }
        OutputFormat::Png => {
            let png = encode_png_rgba(scene.width, scene.height, &frame)?;
            if cfg.emit_checksum {
                let digest = sha256_hex(&png);
                writeln!(io::stderr(), "sha256:{digest}")?;
            }
            out.write_all(&png)?;
        }
    }
    out.flush()?;
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().collect();
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(PipeError::InvalidInput(msg)) => {
            let _ = writeln!(io::stderr(), "cc-vello-pipe error: {msg}");
            ExitCode::from(2)
        }
        Err(PipeError::Io(msg)) => {
            let _ = writeln!(io::stderr(), "cc-vello-pipe io error: {msg}");
            ExitCode::from(1)
        }
    }
}
