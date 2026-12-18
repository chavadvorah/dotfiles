program {{ident}};

{$mode objfpc}{$H+}

uses
  {{ident}}lib;

begin
  WriteLn(Greeting('{{name}}'), ' 2 + 3 = ', Add(2, 3));
end.
