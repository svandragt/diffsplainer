// SPDX-License-Identifier: Apache-2.0
(function () {
    if (typeof Prism === 'undefined' || !Prism || !Prism.languages) return;

    // JavaScript word boundaries split Unicode identifiers.
    function words(list) {
        return new RegExp('(?<!\\p{XID_Continue})(?:' + list + ')(?!\\p{XID_Continue})', 'u');
    }

    Prism.languages.cip = {
        string: /'(?:''|[^'\r\n])*'/,
        comment: { pattern: /#[^\r\n]*/, greedy: true },
        keyword: words('action|assert|case|else|error|for|function|if|import|match|move|output|own|public|range|resource|return|returns|self|test|try|type|unit|using|where|while|with'),
        boolean: words('true|false'),
        constant: words('none'),
        number: /(?<!\p{XID_Continue})[0-9](?:_?[0-9])*(?:\.[0-9](?:_?[0-9])*)?%?/u,
        operator: [words('and|in|is|not|or'), /\/\/|\.\.|[:!=<>]=|[=<>+*\/%-]/],
        punctuation: /[()[\],.:?]/,
    };
}());
