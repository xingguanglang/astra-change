// .NET Framework 4.7.2+, Roslyn 4.14. Framework references: mscorlib,
// System, System.Core, System.Web.Extensions, netstandard (facade).
// Roslyn references: Microsoft.CodeAnalysis, Microsoft.CodeAnalysis.CSharp,
// System.Collections.Immutable, System.Memory. No workspace or MSBuild API.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

public static class Bindings
{
    public sealed class InputFile
    {
        public string path { get; set; }
        public string text { get; set; }
    }

    public sealed class Request
    {
        public InputFile[] files { get; set; }
    }

    // Roslyn spans count UTF-16 code units. Tree-sitter counts UTF-8 bytes.
    // Build once per document. No token boundary can split a surrogate pair.
    private static int[] ByteOffsets(string text)
    {
        int[] offsets = new int[text.Length + 1];
        int bytes = 0;
        for (int i = 0; i < text.Length; ++i)
        {
            offsets[i] = bytes;
            char c = text[i];
            if (c < 0x80) ++bytes;
            else if (c < 0x800) bytes += 2;
            else if (char.IsSurrogatePair(text, i))
            {
                offsets[++i] = bytes;
                bytes += 4;
            }
            else bytes += 3;
        }
        offsets[text.Length] = bytes;
        return offsets;
    }

    private static readonly SymbolDisplayFormat TypeName = new SymbolDisplayFormat(
        globalNamespaceStyle: SymbolDisplayGlobalNamespaceStyle.Omitted,
        typeQualificationStyle: SymbolDisplayTypeQualificationStyle.NameAndContainingTypesAndNamespaces,
        genericsOptions: SymbolDisplayGenericsOptions.None);

    // Compare declarations, not file offsets, parameter names or inferred type
    // arguments. File-local classes can share a source name in different files.
    private static string TargetId(IMethodSymbol method, Compilation compilation)
    {
        for (var owner = method.ContainingType; owner != null; owner = owner.ContainingType)
            if (owner.IsFileLocal) return null;
        var definition = (method.PartialDefinitionPart ?? method).OriginalDefinition;
        string id = DocumentationCommentId.CreateDeclarationId(definition);
        if (string.IsNullOrEmpty(id)) return null;
        // Skip identities Roslyn cannot resolve uniquely back to this declaration.
        var targets = DocumentationCommentId.GetSymbolsForDeclarationId(id, compilation);
        return targets.Length == 1 && SymbolEqualityComparer.Default.Equals(targets[0], definition)
            ? id : null;
    }

    private static string Describe(Diagnostic diagnostic)
    {
        Location where = diagnostic.Location;
        string path = where.IsInSource ? where.SourceTree.FilePath : "<compilation>";
        int line = where.IsInSource ? where.GetLineSpan().StartLinePosition.Line + 1 : 0;
        string message = diagnostic.GetMessage(CultureInfo.InvariantCulture)
            .Replace('\r', ' ').Replace('\n', ' ');
        if (message.Length > 200)
            message = message.Substring(0, char.IsHighSurrogate(message[199]) ? 199 : 200) + "...";
        return path + ":" + line + " " + diagnostic.Id + " " + message;
    }

    private static object Analyze(Request input)
    {
        if (input == null || input.files == null)
            throw new ArgumentException("Missing files.");
        var paths = new HashSet<string>(StringComparer.Ordinal);
        var offsets = new Dictionary<SyntaxTree, int[]>();
        var declarations = new Dictionary<SyntaxTree, Dictionary<int, string>>();
        var trees = new List<SyntaxTree>();
        var options = new CSharpParseOptions(LanguageVersion.Latest,
            DocumentationMode.Parse, SourceCodeKind.Regular);
        bool topLevel = false;
        foreach (InputFile file in input.files)
        {
            if (file == null || string.IsNullOrEmpty(file.path) || file.text == null
                || !paths.Add(file.path))
                throw new ArgumentException("Missing file data or duplicate path.");
            // File names label in-memory trees only. No source path is opened.
            var tree = CSharpSyntaxTree.ParseText(file.text, options, file.path, Encoding.UTF8);
            trees.Add(tree);
            offsets.Add(tree, ByteOffsets(file.text));
            // SpanStart includes attributes but excludes documentation trivia.
            // Restrict targets to explicit methods and constructors indexed by Astra.
            var names = new Dictionary<int, string>();
            foreach (var node in tree.GetRoot().DescendantNodes())
            {
                if (node is MethodDeclarationSyntax method)
                    names[method.SpanStart] = method.Identifier.ValueText;
                else if (node is ConstructorDeclarationSyntax ctor)
                    names[ctor.SpanStart] = ctor.Identifier.ValueText;
            }
            declarations.Add(tree, names);
            topLevel |= tree.GetCompilationUnitRoot().Members.Any(m => m is GlobalStatementSyntax);
        }
        // Only trusted framework assemblies; no user metadata, generators,
        // analyzers, script loaders, project files or emitted assemblies.
        var framework = new MetadataReference[] {
            MetadataReference.CreateFromFile(typeof(object).Assembly.Location),
            MetadataReference.CreateFromFile(typeof(Uri).Assembly.Location),
            MetadataReference.CreateFromFile(typeof(Enumerable).Assembly.Location)
        };
        var kind = topLevel ? OutputKind.ConsoleApplication : OutputKind.DynamicallyLinkedLibrary;
        var compilation = CSharpCompilation.Create("AstraSnapshot", trees, framework,
            new CSharpCompilationOptions(kind, concurrentBuild: false));
        int errors = 0, unbound = 0, external = 0;
        var diagnostics = new List<string>();
        foreach (Diagnostic d in compilation.GetDiagnostics())
        {
            if (d.Severity != DiagnosticSeverity.Error) continue;
            ++errors;
            if (diagnostics.Count < 10) diagnostics.Add(Describe(d));
        }

        var bindings = new List<object>();
        var targetIds = new Dictionary<IMethodSymbol, string>(SymbolEqualityComparer.Default);
        foreach (var tree in trees)
        {
            var model = compilation.GetSemanticModel(tree);
            var sourceOffsets = offsets[tree];
            foreach (var expr in tree.GetRoot().DescendantNodes().OfType<ExpressionSyntax>())
            {
                if (!(expr is InvocationExpressionSyntax)
                    && !(expr is BaseObjectCreationExpressionSyntax)) continue;
                var info = model.GetSymbolInfo(expr);
                if (info.CandidateReason != CandidateReason.None
                    || !(info.Symbol is IMethodSymbol method))
                {
                    ++unbound;
                    continue;
                }
                // Resolve extension syntax and constructed generic calls back to
                // their declarations. Prefer a partial method's implementation.
                method = (method.ReducedFrom ?? method).OriginalDefinition;
                method = method.PartialImplementationPart ?? method;
                if (!SymbolEqualityComparer.Default.Equals(method.ContainingAssembly, compilation.Assembly))
                {
                    ++external;
                    continue;
                }
                var refs = method.DeclaringSyntaxReferences;
                if (method.IsImplicitlyDeclared || refs.Length != 1 ||
                    (method.MethodKind != MethodKind.Ordinary && method.MethodKind != MethodKind.Constructor))
                {
                    ++unbound;
                    continue;
                }
                var decl = refs[0];
                if (!declarations.TryGetValue(decl.SyntaxTree, out var names)
                    || !names.TryGetValue(decl.Span.Start, out string name))
                {
                    ++unbound;
                    continue;
                }
                if (!targetIds.TryGetValue(method, out string targetId))
                    targetIds[method] = targetId = TargetId(method, compilation);
                bindings.Add(new {
                    path = tree.FilePath, start = sourceOffsets[expr.SpanStart],
                    end = sourceOffsets[expr.Span.End],
                    line = tree.GetLineSpan(expr.Span).StartLinePosition.Line + 1,
                    name, type = method.ContainingType.ToDisplayString(TypeName),
                    target_id = targetId,
                    target_path = decl.SyntaxTree.FilePath,
                    target_start = offsets[decl.SyntaxTree][decl.Span.Start]
                });
            }
        }
        return new { bindings, errors, diagnostics, unbound, external };
    }

    public static int Main()
    {
        try
        {
            var utf8 = new UTF8Encoding(false, true);
            var json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
            string raw;
            using (var input = new StreamReader(Console.OpenStandardInput(), utf8, false))
                raw = input.ReadToEnd();
            var result = Analyze(json.Deserialize<Request>(raw));
            using (var output = new StreamWriter(Console.OpenStandardOutput(), utf8))
                output.Write(json.Serialize(result));
            return 0;
        }
        catch (Exception error)
        {
            // Report load failures without exposing input text or local paths.
            for (var e = error; e != null; e = e.InnerException)
            {
                var detail = (e as TypeInitializationException)?.TypeName;
                string file = (e as FileNotFoundException)?.FileName
                    ?? (e as FileLoadException)?.FileName
                    ?? (e as BadImageFormatException)?.FileName;
                if (!string.IsNullOrEmpty(file))
                    detail = file.Substring(file.LastIndexOfAny(new[] {'/', '\\'}) + 1);
                Console.Error.WriteLine("Bindings: {0} (0x{1:X8}) {2}", e.GetType().Name, e.HResult, detail);
            }
            return 1;
        }
    }
}
