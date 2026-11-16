import rayapi from "./rayapi";

// Type-checked only: running it needs the raylib library and a display.
fn main() {
    let c = rayapi::Color { 12, 34, 56, 255 };
    let packed = rayapi::ColorToInt(c);
    var faded = rayapi::Color { .. };
    rayapi::Fade(c, 0.5, faded);
    let title = "c2goose\0";
    rayapi::InitWindow(800, 450, title[0]);
    let red = rayapi::RED;
    assert(rayapi::KEY_ESCAPE == 256 && packed != 0 && red.r == 230);
}
