:- use_module({{ident}}).
:- initialization(main, main).

main :-
    greeting('{{name}}', Greeting),
    writeln(Greeting).
