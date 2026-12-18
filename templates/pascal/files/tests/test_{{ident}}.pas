program test_{{ident}};

{$mode objfpc}{$H+}

uses
  {{ident}}lib;

var
  Failures: Integer = 0;

procedure Check(Ok: Boolean; const What: string);
begin
  if not Ok then
  begin
    WriteLn('FAILED: ', What);
    Inc(Failures);
  end;
end;

begin
  Check(Add(2, 3) = 5, 'Add(2, 3) = 5');
  Check(Greeting('Ada') = 'Hello, Ada!', 'Greeting(''Ada'')');
  if Failures > 0 then
    Halt(1);
  WriteLn('all tests passed');
end.
