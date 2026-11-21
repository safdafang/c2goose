import calendar from "./calendar";

fn main() {
    let stamp = calendar::time(0);
    var date = calendar::tm { .. };
    assert(calendar::local_date(stamp, date) == 1);
    assert(date.tm_year > 100);
    var buf: u8[16];
    let format = "%Y-%m-%d\0";
    assert(calendar::strftime(buf[0], 16, format[0], date) == 10);
    assert(buf[4] == '-' && buf[7] == '-');
}
