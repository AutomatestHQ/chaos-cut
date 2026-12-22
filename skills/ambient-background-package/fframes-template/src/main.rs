// Template main for the ambient background renderer. Copied unchanged by codegen_fframes_ambient.py; lib.rs is generated per package.
#[cfg(all(
    not(test),
    feature = "dynamic-linking",
    any(target_os = "macos", target_os = "linux"), not(target_feature = "crt-static"),
))]
use fframes_dylib as _;
use fframes::{EncoderOptions, RenderOptions, StaticMediaProvider, cli};
use ambient_pkg::{AmbientMedia, AmbientVideo};
use fframes::cli::clap; // the derive below expands to `clap::...`
use std::process::ExitCode;

#[derive(Debug, clap::Args)]
struct VideoArgs {
    #[arg(long, default_value = "ambient", global = true)]
    title: String,
}

fn main() -> ExitCode {
    let args = cli::parse::<VideoArgs>();
    let media = AmbientMedia::prepare().expect("media");
    let title = args.app.title.clone();
    let video = AmbientVideo::new(&media, &title);
    cli::new(
        &video,
        RenderOptions {
            media: Some(&media),
            video_encoder_options: EncoderOptions {
                preferred_encoder: Some("libx264"),
                // intermediate background plate: CRF 16 is generation 1 of the lossy count (house key qa_thresholds.generation_rule)
                codec_params: Some(&[("crf", "16"), ("preset", "slow"), ("tune", "animation")]),
                ..Default::default()
            },
            ..Default::default()
        },
    )
        .args(args)
        .run()
}
