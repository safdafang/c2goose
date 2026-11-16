import ray from "./ray";

fn main() {
    // Small structs passed and returned by value.
    let a = ray::Vector2 { 1.0, 2.0 };
    let b = ray::Vector2 { 3.0, 4.0 };
    var sum = ray::Vector2 { .. };
    ray::Vector2Add(a, b, sum);
    assert(sum.x == 4.0 && sum.y == 6.0);
    assert(ray::Vector2Length(b) == 5.0);

    let x = ray::Vector3 { 1.0, 0.0, 0.0 };
    let y = ray::Vector3 { 0.0, 1.0, 0.0 };
    var cross = ray::Vector3 { .. };
    ray::Vector3CrossProduct(x, y, cross);
    assert(cross.x == 0.0 && cross.y == 0.0 && cross.z == 1.0);

    var m = ray::Matrix { .. };
    ray::MatrixIdentity(m);
    assert(m.m0 == 1.0 && m.m1 == 0.0 && m.m15 == 1.0);

    assert(ray::Clamp(5.0, 0.0, 1.0) == 1.0);
    assert(ray::PI > 3.14 && ray::PI < 3.15);
}
