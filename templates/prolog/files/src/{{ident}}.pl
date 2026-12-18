:- module({{ident}}, [greeting/2]).

%!  greeting(+Name, -Greeting) is det.
%
%   Greeting is an atom saying hello to Name.
greeting(Name, Greeting) :-
    format(atom(Greeting), "Hello, ~w!", [Name]).
