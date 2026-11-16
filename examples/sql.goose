import sql from "./sql";
import ffi;

fn main() {
    assert(ffi::cstr(sql::sqlite3_libversion()) == sql::SQLITE_VERSION);
    assert(sql::SQLITE_IOERR_READ == 266);

    var db: u64 = 0;
    let path = ":memory:\0";
    assert(sql::sqlite3_open(path[0], db) == sql::SQLITE_OK);

    // A callback parameter is an address token; 0 passes none.
    let setup = "CREATE TABLE t(name TEXT, n INTEGER);\0";
    assert(sql::sqlite3_exec(db, setup[0], 0, 0, 0) == sql::SQLITE_OK);

    // Prepared statement; SQLITE_TRANSIENT is a pointer-valued macro.
    var stmt: u64 = 0;
    let insert = "INSERT INTO t VALUES(?1, ?2);\0";
    assert(sql::sqlite3_prepare_v2(db, insert[0], -1, stmt, 0) == sql::SQLITE_OK);
    let name = "goose\0";
    assert(sql::sqlite3_bind_text(stmt, 1, name[0], -1, sql::SQLITE_TRANSIENT) == sql::SQLITE_OK);
    assert(sql::sqlite3_bind_int(stmt, 2, 7) == sql::SQLITE_OK);
    assert(sql::sqlite3_step(stmt) == sql::SQLITE_DONE);
    assert(sql::sqlite3_finalize(stmt) == sql::SQLITE_OK);

    let select = "SELECT n, name FROM t;\0";
    assert(sql::sqlite3_prepare_v2(db, select[0], -1, stmt, 0) == sql::SQLITE_OK);
    assert(sql::sqlite3_step(stmt) == sql::SQLITE_ROW);
    assert(sql::sqlite3_column_int(stmt, 0) == 7);
    assert(ffi::cstr(sql::sqlite3_column_text(stmt, 1)) == "goose");
    assert(sql::sqlite3_finalize(stmt) == sql::SQLITE_OK);

    // A C callback from the config, with a Goose buffer as its user data.
    var first: u8[32];
    let query = "SELECT name FROM t;\0";
    let user = sql::address_of(first[0]);
    assert(sql::sqlite3_exec(db, query[0], sql::copy_first_address(), user, 0) == sql::SQLITE_OK);
    assert(ffi::cstr(user) == "goose");

    // A variadic function through a fixed wrapper.
    let s = "abc\0";
    let quoted = sql::quote_text(s[0]);
    assert(ffi::cstr(quoted) == "'abc'");
    sql::sqlite3_free(quoted);

    assert(sql::sqlite3_close(db) == sql::SQLITE_OK);
}
